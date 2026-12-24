//! Private Lab v1 contracts. The webview supplies typed options and identifiers,
//! never a URL, deployment target, executable path or long-lived credential.
use crate::{report, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;

mod adapter;

const ADAPTER_CONTEXT: u32 = 65536;

// Retain the first thinking profile for archived runs and older agent health responses.
fn thinking_context(context: u32) -> bool {
    matches!(context, 32768 | ADAPTER_CONTEXT)
}
pub const INVALID: &str = "Invalid Windows agent response. Check the Lab versions and saved run.";
pub const MAX_EVENTS: u32 = 16_000;
pub const TRACE_BYTES: usize = 16 * 1024 * 1024;

pub fn hex_id(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

pub(crate) fn approved(model: &str) -> bool {
    matches!(model, "qwen3.5:9b" | "qwen3.5:9b-q4_K_M")
}

// This checks the wire format only. Health::allows binds the selection to
// the independent candidate approval on the paired workstation.
pub(crate) fn valid_candidate(
    baseline: &str,
    candidate: Option<&str>,
    digest: Option<&str>,
) -> bool {
    let (model, digest) = match (candidate, digest) {
        (None, None) => return true,
        (Some(model), Some(digest)) => (model, digest),
        _ => return false,
    };
    let part = |s: &str, tag: bool| {
        s.bytes()
            .next()
            .is_some_and(|b| b.is_ascii_alphanumeric() || (tag && b == b'_'))
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
    };
    if model.len() > 128 || model == baseline || !hex_id(digest, 64) {
        return false;
    }
    let lower = model.to_ascii_lowercase();
    ![":local", ":cloud", "-cloud"]
        .iter()
        .any(|s| lower.ends_with(s))
        && match model.split_once(':') {
            Some((name, tag)) => part(name, false) && part(tag, true),
            None => part(model, false),
        }
}

// Untagged Ollama names appear as :latest in inventory and residency evidence.
fn candidate_tag(model: &str) -> String {
    if model.contains(':') {
        model.to_owned()
    } else {
        format!("{model}:latest")
    }
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum Suite {
    Compatibility,
    Diagnostic,
    Qualification,
    Ifeval,
    #[serde(rename = "mmlu_pro")]
    MmluPro,
    #[serde(rename = "assistant_pilot")]
    AssistantPilot,
    #[serde(rename = "assistant_matched")]
    AssistantMatched,
    #[serde(rename = "phase_f")]
    PhaseF,
    #[serde(rename = "phase_1_adapter")]
    Phase1Adapter,
    #[serde(rename = "phase_1_adapter_full")]
    Phase1AdapterFull,
}

impl Suite {
    pub fn research(self) -> bool {
        matches!(
            self,
            Self::AssistantPilot | Self::AssistantMatched | Self::PhaseF
        )
    }

    pub fn landscape(self) -> bool {
        matches!(self, Self::Ifeval | Self::MmluPro)
    }

    fn adapter(self) -> bool {
        matches!(self, Self::Phase1Adapter | Self::Phase1AdapterFull)
    }
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct FamilyApproval {
    pub family: String,
    pub tag: String,
    pub digest: String,
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    pub suite: Suite,
    pub model: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub candidate_model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub candidate_digest: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub family_approvals: Option<Vec<FamilyApproval>>,
    pub context: u32,
    pub configuration: String,
    pub repeats: u8,
    pub seed: u32,
}

// Only development presets from the paired Agent protocol. The six-stage
// test report and the historical pilot contracts use their original settings.
fn development_profile(profile: &str) -> bool {
    if profile.len() > 96 {
        return false;
    }
    let fields: Vec<_> = profile.split(':').collect();
    let [preset, family, difficulty, panel, mode, budget, detail] = fields[..] else {
        return false;
    };
    let focused = matches!(
        family,
        "reasoning"
            | "engineering"
            | "memory"
            | "tools"
            | "planning"
            | "metacognition"
            | "longitudinal"
            | "robustness"
    );
    let ablation = matches!(
        panel,
        "memory"
            | "metacognition"
            | "planning"
            | "verification"
            | "adaptive"
            | "context"
            | "recovery"
            | "tools"
    );
    let regular = matches!(panel, "all" | "strong" | "core");
    let valid_set = match preset {
        "capability" => focused && regular,
        "ablation" => family == "all" && ablation,
        "quick" | "full" | "regression" => family == "all" && regular,
        _ => false,
    };
    valid_set
        && matches!(difficulty, "0" | "1" | "2" | "3" | "4")
        && matches!(mode, "practical" | "equal_budget")
        && matches!(budget, "standard" | "compact")
        && matches!(detail, "trace" | "summary")
}

impl Settings {
    fn thinking(&self) -> bool {
        self.suite.adapter() && thinking_context(self.context)
    }

    pub fn valid(&self) -> bool {
        if !valid_candidate(
            &self.model,
            self.candidate_model.as_deref(),
            self.candidate_digest.as_deref(),
        ) || (self.candidate_model.is_some() && !self.suite.adapter())
            || (self.suite == Suite::Phase1AdapterFull && self.candidate_model.is_none())
            || self.family_approvals.as_ref().is_some_and(|models| {
                self.suite != Suite::Phase1AdapterFull
                    || !self.thinking()
                    || !adapter::valid_approvals(
                        &self.model,
                        self.candidate_model.as_deref(),
                        self.candidate_digest.as_deref(),
                        models,
                    )
            })
        {
            return false;
        }
        if self.suite == Suite::PhaseF {
            return approved(&self.model)
                && self.context == 8192
                && self.seed == 313
                && (1..=2).contains(&self.repeats)
                && development_profile(&self.configuration);
        }
        approved(&self.model)
            // Keep 8K and 32K archives readable. Health::allows pins live jobs to 64K.
            && (self.context == 8192 || self.thinking())
            && (matches!(self.configuration.as_str(), "baseline" | "heldout")
                || (self.suite == Suite::Phase1Adapter && adapter::allowed(&self.configuration)))
            && (1..=5).contains(&self.repeats)
            && self.seed <= i32::MAX as u32
            && (self.suite == Suite::Qualification
                || (self.seed == 313
                    && (self.suite == Suite::Phase1Adapter || self.configuration == "baseline")
                    && match self.suite {
                        Suite::AssistantPilot | Suite::AssistantMatched => self.repeats == 2,
                        Suite::Ifeval | Suite::MmluPro => self.repeats <= 3,
                        _ => self.repeats == 1,
                    }))
    }

    fn restricted(&self) -> bool {
        self.suite.landscape()
            || self.suite.research()
            || self.suite.adapter()
            || self.configuration == "heldout"
    }

    pub fn label(&self) -> &str {
        match self.suite {
            Suite::Diagnostic => "diagnostic",
            Suite::Compatibility => "compatibility",
            Suite::Qualification => &self.configuration,
            Suite::Ifeval => "ifeval",
            Suite::MmluPro => "mmlu_pro",
            Suite::AssistantPilot => "assistant_pilot",
            Suite::AssistantMatched => "assistant_matched",
            Suite::PhaseF => "phase_f",
            Suite::Phase1Adapter => "phase_1_adapter",
            Suite::Phase1AdapterFull => "phase_1_adapter_full",
        }
    }
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct Run {
    pub id: String,
    pub status: String,
    pub settings: Settings,
    pub utc: String,
    pub commit: String,
    pub last_seq: u32,
    pub error: Option<String>,
}

impl Run {
    pub fn terminal(&self) -> bool {
        !matches!(self.status.as_str(), "running" | "cancelling")
    }

    pub fn valid(&self) -> bool {
        hex_id(&self.id, 32)
            && hex_id(&self.commit, 40)
            && self.settings.valid()
            && report::timestamp(&self.utc)
            && self.last_seq <= MAX_EVENTS
            && self.error.as_deref().is_none_or(report::code)
            && matches!(
                self.status.as_str(),
                "running" | "cancelling" | "succeeded" | "failed" | "cancelled" | "interrupted"
            )
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct System {
    total_bytes: u64,
    available_bytes: u64,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Gpu {
    name: String,
    driver: String,
    total_mib: u32,
    free_mib: u32,
    utilization_pct: Option<u8>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Ollama {
    version: String,
    residency: String,
    placement: Option<String>,
    context_length: Option<u32>,
    size_vram: Option<u64>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Landscape {
    v: u8,
    ready: bool,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Health {
    v: u8,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub report_v: Option<u8>,
    platform: String,
    python: String,
    cpu_pct: Option<f64>,
    system: Option<System>,
    gpu: Option<Gpu>,
    ollama: Option<Ollama>,
    error: Option<String>,
    pub commit: String,
    pub model: String,
    pub digest: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub candidate_model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub candidate_digest: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub adapter_identity: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub adapter_context: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub family_approvals: Option<Vec<FamilyApproval>>,
    contexts: Vec<u32>,
    suites: Vec<Suite>,
    #[serde(skip_serializing_if = "Option::is_none")]
    landscape: Option<Landscape>,
    #[serde(skip_serializing_if = "Option::is_none")]
    research: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    phase_f: Option<bool>,
    pub latest: Option<Run>,
}

impl Health {
    pub fn supports(&self, suite: Suite) -> bool {
        self.suites.contains(&suite)
    }

    pub fn allows(&self, settings: &Settings) -> bool {
        settings.valid()
            && self.model == settings.model
            && self.supports(settings.suite)
            && (!settings.suite.adapter()
                || (settings.context == ADAPTER_CONTEXT
                    && self.adapter_context == Some(ADAPTER_CONTEXT)))
            && (settings.suite != Suite::Phase1AdapterFull
                || (self.adapter_identity.as_deref() == Some("verified")
                    && self.family_approvals == settings.family_approvals))
            && (settings.candidate_model.is_none()
                || (self.report_v == Some(1)
                    && self.candidate_model == settings.candidate_model
                    && self.candidate_digest == settings.candidate_digest))
            && (settings.suite != Suite::PhaseF
                || (self.phase_f == Some(true) && self.report_v == Some(1)))
            && (!settings.suite.research()
                || (self.research == Some(true)
                    && self.landscape.as_ref().is_some_and(|l| l.ready)))
            && (!settings.suite.landscape()
                || self.landscape.as_ref().is_some_and(|l| l.v == 1 && l.ready))
    }

    pub fn valid(&self) -> bool {
        self.v == 1
            && self.report_v.is_none_or(|v| v == 1)
            && approved(&self.model)
            && valid_candidate(
                &self.model,
                self.candidate_model.as_deref(),
                self.candidate_digest.as_deref(),
            )
            && (self.candidate_model.is_none() || self.supports(Suite::Phase1Adapter))
            && self.adapter_context.is_none_or(thinking_context)
            && self.family_approvals.as_ref().is_none_or(|models| {
                self.adapter_context.is_some_and(thinking_context)
                    && adapter::valid_approvals(
                        &self.model,
                        self.candidate_model.as_deref(),
                        self.candidate_digest.as_deref(),
                        models,
                    )
            })
            && self
                .adapter_identity
                .as_deref()
                .is_none_or(|status| match status {
                    "verified" => self.candidate_model.is_some(),
                    "model_identity_mismatch" | "unapproved_candidate" | "busy" => true,
                    _ => false,
                })
            && self.landscape.as_ref().is_none_or(|l| l.v == 1)
            && (self.suites.contains(&Suite::PhaseF) == (self.phase_f == Some(true)))
            && (self.phase_f != Some(true)
                || (self.research == Some(true) && self.report_v == Some(1)))
            && self
                .latest
                .as_ref()
                .is_none_or(|r| r.settings.suite != Suite::PhaseF || self.phase_f == Some(true))
            && [Suite::AssistantPilot, Suite::AssistantMatched]
                .iter()
                .all(|s| self.suites.contains(s) == (self.research == Some(true)))
            && self
                .latest
                .as_ref()
                .is_none_or(|r| !r.settings.suite.research() || self.research == Some(true))
            && [Suite::Ifeval, Suite::MmluPro]
                .iter()
                .all(|s| self.suites.contains(s) == self.landscape.is_some())
            && self
                .suites
                .iter()
                .enumerate()
                .all(|(i, s)| !self.suites[..i].contains(s))
            && self
                .latest
                .as_ref()
                .is_none_or(|r| !r.settings.suite.landscape() || self.landscape.is_some())
            && self.contexts == [8192]
            && hex_id(&self.commit, 40)
            && hex_id(&self.digest, 64)
            && self.latest.as_ref().is_none_or(Run::valid)
            && self.cpu_pct.is_none_or(|n| (0.0..=100.0).contains(&n))
            && self
                .system
                .as_ref()
                .is_none_or(|s| s.available_bytes <= s.total_bytes)
            && self.gpu.as_ref().is_none_or(|g| {
                g.free_mib <= g.total_mib && g.utilization_pct.is_none_or(|u| u <= 100)
            })
            && self.error.as_deref().is_none_or(report::code)
    }
}

// Only the authenticated, reviewed agent can produce a trace. Imports do not
// accept remote envelopes. Check again for private fields and hidden output
// before sending events to the renderer or writing an archive.
fn public(value: &Value, restricted: bool, depth: u8, gate_report: bool) -> bool {
    if depth > 16 {
        return false;
    }
    match value {
        Value::Object(map) => map.iter().all(|(key, v)| {
            // The adapter's top-level result contains scores. Its children remain restricted.
            let scores = gate_report && key == "result" && v.is_object();
            let key = key.to_ascii_lowercase();
            !matches!(
                key.as_str(),
                "reasoning"
                    | "thinking_content"
                    | "analysis"
                    | "chain_of_thought"
                    | "answer_key"
                    | "private_key"
                    | "authorization"
                    | "token"
                    | "secret"
                    | "password"
                    | "api_key"
                    | "account"
                    | "session"
            ) && (key != "thinking"
                || v == false
                || (v == true
                    && value["context"]
                        .as_u64()
                        .and_then(|n| u32::try_from(n).ok())
                        .is_some_and(thinking_context)))
                && !(restricted
                    && !v.is_null()
                    && !scores
                    && matches!(
                        key.as_str(),
                        "prompt"
                            | "response"
                            | "arguments"
                            | "result"
                            | "verified_result"
                            | "review_text"
                            | "messages"
                    ))
                && public(v, restricted, depth + 1, false)
        }),
        Value::Array(items) => items
            .iter()
            .all(|v| public(v, restricted, depth + 1, false)),
        Value::String(s) => report::visible(s),
        Value::Number(_) => report::safe_numbers(value),
        _ => true,
    }
}

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub seq: u32,
    utc: String,
    pub kind: String,
    pub data: Value,
}

impl Event {
    pub fn valid(&self, run: &Run, expected: u32) -> bool {
        let d = &self.data;
        if self.seq != expected
            || self.seq > run.last_seq
            || !report::timestamp(&self.utc)
            || !d.is_object()
            || !public(d, run.settings.restricted(), 0, false)
            || (run.settings.suite.landscape() && !report::landscape::event_allowed(self))
            || (run.settings.suite.research()
                && !match run.settings.suite {
                    Suite::PhaseF => report::phase_f::event_allowed(self),
                    _ => report::research::event_allowed(self),
                })
            || serde_json::to_vec(d).map_or(true, |v| v.len() > 65536)
        {
            return false;
        }
        let task = d["task"].as_str().is_some_and(report::code)
            && d["arm"].as_str().is_some_and(report::code)
            && d["repeat"]
                .as_u64()
                .is_some_and(|r| r > 0 && r <= run.settings.repeats as u64);
        if self.seq == 1 && self.kind != "run_started" {
            return false;
        }
        if d.as_object().is_none_or(|fields| {
            fields.iter().any(|(key, v)| {
                (key.ends_with("_ns") || key.ends_with("_bytes") || key.ends_with("_tokens"))
                    && !v.is_null()
                    && !v.is_u64()
            })
        }) {
            return false;
        }
        let round = d["model_round"]
            .as_u64()
            .is_some_and(|n| (1..=64).contains(&n));
        let allowed_text = |key: &str| {
            d["restricted"].is_boolean()
                && if d["restricted"] == true {
                    d[key].is_null()
                } else {
                    d[key].is_string()
                }
        };
        let tool = task && d["name"].as_str().is_some_and(report::code);
        match self.kind.as_str() {
            "run_started" => {
                self.seq == 1
                    && d["commit"] == run.commit
                    && d["family_approvals"] == serde_json::json!(run.settings.family_approvals)
                    && match (
                        &run.settings.candidate_model,
                        &run.settings.candidate_digest,
                    ) {
                        (Some(name), Some(digest)) => {
                            d["candidate_model"] == *name && d["candidate_digest"] == *digest
                        }
                        (None, None) => {
                            d.get("candidate_model").is_none()
                                && d.get("candidate_digest").is_none()
                        }
                        _ => false,
                    }
                    && serde_json::from_value::<Suite>(d["suite"].clone()).ok()
                        == Some(run.settings.suite)
                    && (d["digest"].as_str().is_some_and(|id| hex_id(id, 64))
                        || (run.settings.suite == Suite::Compatibility && d["digest"].is_null()))
            }
            "run_completed" => {
                run.terminal()
                    && self.seq == run.last_seq
                    && d["status"] == run.status
                    && d["error"] == serde_json::json!(run.error)
                    && d.get("execution_status").is_none_or(|status| {
                        status
                            == if run.status == "succeeded" {
                                "completed"
                            } else {
                                &run.status
                            }
                    })
                    && (d.get("outcomes").is_none()
                        || ((run.settings.suite == Suite::Qualification
                            || run.settings.suite.landscape())
                            && run.status == "succeeded"
                            && d["execution_status"] == "completed"))
            }
            "environment_validated" => {
                d["version"].is_string() && d["gpu"].is_object() && d["before"].is_object()
            }
            "resources" => task && d["provider"].is_object() && d["gpu"].is_object(),
            "error" => d["error"].as_str().is_some_and(report::code),
            "compatibility_progress" => {
                run.settings.suite == Suite::Compatibility
                    && (d["completed"].is_u64() || d["outcome"].is_string())
            }
            "system_sample" => d.get("cpu_pct").is_some() && d.get("gpu").is_some(),
            "model_identity" => {
                d["context"] == run.settings.context
                    && if run.settings.thinking() {
                        d["thinking"] == true && d["thinking_capable"] == true
                    } else {
                        d.get("thinking").is_none_or(|value| value == false)
                    }
                    && d["digest"].as_str().is_some_and(|id| hex_id(id, 64))
                    && (d["tag"] == run.settings.model
                        || run.settings.candidate_model.as_deref().is_some_and(|name| {
                            d["tag"] == candidate_tag(name)
                                && d["digest"].as_str() == run.settings.candidate_digest.as_deref()
                        })
                        || run
                            .settings
                            .family_approvals
                            .as_ref()
                            .is_some_and(|models| {
                                models
                                    .iter()
                                    .any(|m| d["tag"] == m.tag && d["digest"] == m.digest)
                            }))
            }
            "task_started" => task && allowed_text("prompt"),
            "profile_selected" => task && d["profile"].is_string(),
            "prompt_submitted" => {
                task && round
                    && allowed_text("prompt")
                    && d["tools"].is_array()
                    && if d["restricted"] == true {
                        d.get("context").is_none()
                    } else {
                        d["context"]
                            .as_array()
                            .is_some_and(|a| a.iter().all(Value::is_string))
                    }
            }
            "generation_started" | "generation_completed" => task && round,
            "response" => task && allowed_text("response"),
            "tool_proposed" => tool && round,
            "tool_executed" => {
                tool && d["execution"].is_boolean()
                    && (d["arguments"].is_null() || d["arguments"].is_object())
            }
            "tool_verified" => {
                tool && d["verified"].is_boolean()
                    && (d["result"].is_null() || (d["verified"] == true && d["result"].is_string()))
            }
            "evaluation" => {
                task && d["scores"]
                    .as_object()
                    .is_some_and(|o| o.values().all(Value::is_boolean))
            }
            "task_completed" => task && d["status"].as_str().is_some_and(report::code),
            _ => false,
        }
    }
}

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Remote {
    pub v: u8,
    pub run: Run,
    pub events: Vec<Event>,
    pub report: Value,
}

impl Remote {
    // Only called on a validated envelope. Phase B returned benchmark_failed for
    // mixed schedules. Never replace the archived report or its original events.
    pub fn legacy_completion(&self) -> bool {
        self.run.settings.suite == Suite::Qualification
            && self.run.status == "failed"
            && self.run.error.as_deref() == Some("benchmark_failed")
            && self
                .events
                .last()
                .is_some_and(|e| e.data.get("execution_status").is_none())
            && self.report["complete"] == true
            && self.report["rows"]
                .as_array()
                .is_some_and(|rows| rows.iter().any(|row| row["status"] != "succeeded"))
            && self.live_evidence()
            && self.qualification_evidence()
    }

    fn live_evidence(&self) -> bool {
        let model = &self.report["checks"]["model"];
        !model.is_null()
            && self.events.iter().any(|e| {
                e.kind == "model_identity"
                    && e.data["tag"] == model["tag"]
                    && e.data["digest"] == model["digest"]
            })
            && self
                .events
                .iter()
                .any(|e| e.kind == "environment_validated")
            && match self.run.settings.suite {
                Suite::Phase1Adapter | Suite::Phase1AdapterFull => self.adapter_evidence(),
                _ => self.events.iter().any(|e| e.kind == "generation_completed"),
            }
    }

    fn adapter_preflight(
        &self,
        identity: &Event,
        env: &Event,
        model: &Value,
        batched: bool,
    ) -> bool {
        let observed = &identity.data;
        if identity.kind != "model_identity"
            || env.kind != "environment_validated"
            || ["tag", "digest", "context", "thinking", "quantization"]
                .iter()
                .any(|&field| observed[field] != model[field])
            || ["thinking_capable", "thinking_default"]
                .iter()
                .any(|&field| observed.get(field) != model.get(field))
        {
            return false;
        }
        // Older reports predate the separate capability and model default.
        match (model.get("thinking_capable"), model.get("thinking_default")) {
            (None, None) => {}
            (Some(capable), Some(default))
                if capable.is_boolean() && (default.is_boolean() || default.is_null()) => {}
            _ => return false,
        }
        // Legacy reports omitted advertised_context. Ollama's parameters_sha256
        // describes runtime defaults and can vary between loads of the same model.
        !batched
            || (env.data["before"]["residency"] == "cold"
                && observed["advertised_context"] == model["advertised_context"]
                && model["advertised_context"]
                    .as_u64()
                    .is_some_and(|limit| limit >= u64::from(self.run.settings.context))
                && observed.get("template_sha256") == model.get("template_sha256")
                && model.get("template_sha256").is_some_and(|hash| {
                    hash.is_null() || hash.as_str().is_some_and(|s| hex_id(s, 64))
                }))
    }

    // Reports pair scores by fixture. Journals record the actual execution order.
    fn adapter_evidence(&self) -> bool {
        let batched = match self.report.get("execution_order") {
            None if self.run.settings.suite == Suite::Phase1AdapterFull => true,
            None if !self.run.settings.thinking() => false, // Archived workers alternated arms.
            Some(order) if order == "batched" => true,
            _ => return false,
        };
        let switching = self.run.settings.candidate_model.is_some();
        let mut tasks = self.events.iter().filter(|e| {
            matches!(e.kind.as_str(), "task_started" | "task_completed")
                || ((batched || switching)
                    && matches!(e.kind.as_str(), "model_identity" | "environment_validated"))
        });

        let Some(calls) = adapter::calls(self, batched) else {
            return false;
        };
        for call in &calls {
            let (trace, pair) = call.row;
            let (arm, score, latency, error) = if call.candidate {
                (
                    "candidate",
                    "candidate_score",
                    "candidate_latency_ms",
                    "candidate_error",
                )
            } else {
                (
                    "baseline",
                    "baseline_score",
                    "baseline_latency_ms",
                    "baseline_error",
                )
            };
            if trace["id"] != pair["id"]
                || trace["family"] != pair["family"]
                || !trace["family"].as_str().is_some_and(report::code)
            {
                return false;
            }
            if let Some(model) = call.preflight {
                let (Some(identity), Some(env)) = (tasks.next(), tasks.next()) else {
                    return false;
                };
                if !self.adapter_preflight(identity, env, model, batched) {
                    return false;
                }
            }
            let (Some(start), Some(end)) = (tasks.next(), tasks.next()) else {
                return false;
            };
            let Some(ns) = end.data["elapsed_ns"].as_u64() else {
                return false;
            };
            let expected = match (end.data["status"].as_str(), trace.get(error)) {
                (Some("succeeded"), None) if end.data["error"].is_null() => 1.0,
                (Some("failed"), None) if end.data["error"] == "incorrect_reasoning" => 0.0,
                (Some("failed"), Some(reason))
                    if self.run.settings.context == ADAPTER_CONTEXT
                        && reason == &end.data["error"]
                        && reason
                            .as_str()
                            .and_then(|s| s.strip_prefix("model_error:"))
                            .is_some_and(report::code) =>
                {
                    0.0
                }
                _ => return false,
            };
            if start.kind != "task_started"
                || start.data["restricted"] != true
                || end.kind != "task_completed"
                || [start, end].iter().any(|e| {
                    e.data["task"] != trace["id"]
                        || e.data["family"] != trace["family"]
                        || e.data["arm"] != arm
                        || e.data["scored"] != true
                        || e.data["total"] != calls.len()
                        || e.data.get("mol_suite").map(Value::as_str) != call.mol_suite.map(Some)
                        || e.data.get("routing_predicted")
                            != call.mol_suite.map(|_| &trace["routing_predicted"])
                })
                || trace[score] != pair[arm]
                || trace[score] != expected
                || trace[latency].as_f64() != Some(ns as f64 / 1_000_000.0)
            {
                return false;
            }
        }
        tasks.next().is_none()
    }

    fn qualification_evidence(&self) -> bool {
        let r = &self.report;
        let checks = &r["checks"];
        let initial = &checks["gpu_before"];
        let resident = |snapshot: &Value| {
            let p = &snapshot["provider"];
            let gpu = &snapshot["gpu"];
            p["placement"] == "gpu"
                && p["context_length"] == self.run.settings.context
                && p["size_vram"] == p["size"]
                && p["size"].as_u64().is_some_and(|n| n > 0)
                && gpu["driver"] == initial["driver"]
                && gpu["total_mib"] == initial["total_mib"]
        };
        let paired = |row: &Value| resident(&row["before"]) && resident(&row["after"]);
        let Some(rows) = r["rows"].as_array() else {
            return false;
        };
        checks["version"].is_string()
            && checks["before"].is_object()
            && checks["warmup"]["mode"] == "instant"
            && resident(&checks["resident"])
            && r["interruption"]
                .as_array()
                .is_some_and(|probes| probes.iter().all(|p| p["cancelled"] == true && paired(p)))
            && rows.iter().all(paired)
            && {
                let identity = |row: &Value| {
                    ["arm", "task", "repeat", "status", "error", "elapsed_ns"]
                        .map(|k| row[k].clone())
                };
                self.events
                    .iter()
                    .filter(|e| e.kind == "task_completed" && e.data["scored"] == true)
                    .map(|e| identity(&e.data))
                    .eq(rows.iter().map(identity))
            }
    }

    pub fn validate(&self) -> Result<()> {
        let run = &self.run;
        let r = &self.report;
        let s = &run.settings;
        let succeeded = run.status == "succeeded";
        if self.v != 1
            || !run.valid()
            || !run.terminal()
            || self.events.len() != run.last_seq as usize
            || !self
                .events
                .iter()
                .enumerate()
                .all(|(i, e)| e.valid(run, i as u32 + 1))
            || self.events.first().is_none_or(|e| e.kind != "run_started")
            || self.events.last().is_none_or(|e| e.kind != "run_completed")
            || !match s.suite {
                Suite::Phase1AdapterFull if !r.is_null() => adapter::public_full(r),
                _ => public(r, s.restricted(), 0, s.suite == Suite::Phase1Adapter),
            }
        {
            return Err(INVALID);
        }
        if r.is_null() && !succeeded {
            return Ok(());
        }
        if !r.is_object() || r["platform"] != "win32" {
            return Err(INVALID);
        }
        if s.suite == Suite::Compatibility {
            if r["outcome"].is_string()
                && r.get("simulations").is_none_or(valid_simulations)
                && (!succeeded
                    || (r["outcome"] == "OK"
                        && r["exit_code"] == 0
                        && r["tests"].as_u64().is_some_and(|n| n > 0)))
            {
                return Ok(());
            }
            return Err(INVALID);
        }
        let model = &r["checks"]["model"];
        if r["scope"] != "live"
            || !r["checks"].is_object()
            || !r["utc"].as_str().is_some_and(report::timestamp)
            || (!model.is_null()
                && (model["tag"] != s.model
                    || model["context"] != s.context
                    || model["digest"] != self.events[0].data["digest"]
                    || model["thinking"] != s.thinking()
                    || model["quantization"] != "Q4_K_M"
                    || !model["digest"].as_str().is_some_and(|d| hex_id(d, 64))))
            || (succeeded && !self.live_evidence())
        {
            return Err(INVALID);
        }
        if s.suite == Suite::PhaseF {
            if !succeeded || !report::phase_f::valid(self) {
                return Err(INVALID);
            }
        } else if s.suite.research() {
            if !succeeded || !report::research::valid(self) {
                return Err(INVALID);
            }
        } else if s.suite.landscape() {
            if !succeeded || !report::landscape::valid(self) {
                return Err(INVALID);
            }
        } else if s.suite.adapter() {
            let candidate = s.candidate_model.as_ref().unwrap_or(&s.model);
            if let Some(digest) = &s.candidate_digest {
                let checks = &r["checks"]["candidate_model"];
                if checks["tag"] != candidate_tag(candidate)
                    || checks["digest"] != *digest
                    || checks["context"] != s.context
                    || checks["thinking"] != s.thinking()
                    || checks["quantization"] != "Q4_K_M"
                {
                    return Err(INVALID);
                }
            } else if r["checks"].get("candidate_model").is_some() {
                return Err(INVALID);
            }
            if !succeeded
                || r["suite"] != s.label()
                || r["complete"] != true
                || r["baseline_model"] != s.model
                || r["candidate_model"] != *candidate
            {
                return Err(INVALID);
            }
        } else if s.suite == Suite::Qualification {
            if r["suite"] != s.configuration
                || r["repeats"] != s.repeats
                || r["seed"] != s.seed
                || (succeeded && r["complete"] != true)
            {
                return Err(INVALID);
            }
            let normalized = report::normalize(&serde_json::to_vec(r).map_err(|_| INVALID)?)?;
            if normalized != *r {
                return Err(INVALID);
            }
            let terminal = &self.events.last().ok_or(INVALID)?.data;
            if succeeded
                && terminal.get("execution_status").is_some()
                && (!self.qualification_evidence() || !matches_outcomes(r, &terminal["outcomes"]))
            {
                return Err(INVALID);
            }
        } else if r["ok"] != succeeded
            || (succeeded && !diagnostic_evidence(&r["checks"], s.context))
        {
            return Err(INVALID);
        }
        Ok(())
    }
}

fn valid_simulations(value: &Value) -> bool {
    let Some(rows) = value.as_object() else {
        return false;
    };
    rows.iter().all(|(key, row)| {
        let Some(fields) = row.as_object() else {
            return false;
        };
        if !matches!(
            key.as_str(),
            "cognitive" | "reasoning_candidate" | "longitudinal"
        ) {
            return false;
        }
        if let Some(error) = fields.get("error") {
            return fields.len() == 1 && matches!(error.as_str(), Some("failed" | "unavailable"));
        }
        fields.len() == 3
            && matches!((row["passed"].as_u64(), row["tasks"].as_u64()),
                (Some(passed), Some(tasks)) if passed <= tasks && tasks > 0)
            && if key == "longitudinal" {
                row["revision"] == "synthetic-v1"
            } else {
                row["revision"].as_str().is_some_and(|s| hex_id(s, 64))
            }
    })
}

// The terminal counters must describe the preserved rows. A turn with multiple
// failed checks contributes one evaluation miss, and runtime failures stay separate.
fn matches_outcomes(report: &Value, outcomes: &Value) -> bool {
    let Some(rows) = report["rows"].as_array() else {
        return false;
    };
    let succeeded = rows.iter().filter(|row| row["status"] == "succeeded");
    let successes = succeeded.clone().count();
    let misses = succeeded
        .filter(|row| {
            [
                "answer_correct",
                "instruction_following",
                "recall",
                "tool_selection",
                "multistep",
                "source_grounded",
                "abstention",
            ]
            .iter()
            .any(|&k| row[k] == false)
                || row["unsupported_answer"] == true
                || row["incorrect_claim"] == true
        })
        .count();
    outcomes["scheduled"] == report["scheduled"]
        && outcomes["captured"] == rows.len()
        && outcomes["runtime_successes"] == successes
        && outcomes["runtime_failures"] == rows.len() - successes
        && outcomes["evaluation_misses"] == misses
}

// A successful diagnostic must carry the benchmark's independent placement
// evidence for every probe. A successful status alone is insufficient.
fn diagnostic_evidence(checks: &Value, context: u32) -> bool {
    let initial = &checks["gpu_before"];
    initial["name"] == "NVIDIA GeForce RTX 5080"
        && checks["cancellation"]["cancelled"] == true
        && [
            "instant",
            "warm",
            "memory",
            "follow_up",
            "tools",
            "cancellation",
        ]
        .iter()
        .all(|&label| {
            let probe = &checks[label];
            let gpu = &probe["gpu"];
            let loaded = &probe["after"];
            gpu["name"] == initial["name"]
                && gpu["driver"] == initial["driver"]
                && gpu["total_mib"] == initial["total_mib"]
                && loaded["placement"] == "gpu"
                && loaded["residency"] == "warm"
                && loaded["context_length"] == context
                && loaded["size_vram"] == loaded["size"]
                && loaded["size"].as_u64().is_some_and(|bytes| bytes > 0)
        })
}
