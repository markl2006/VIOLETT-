//! Private Lab v1 contracts. The webview supplies typed options and identifiers,
//! never a URL, revision, command line, filesystem path or long-lived credential.
use crate::{report, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const INVALID: &str = "Invalid Windows agent response. Check the Lab versions and saved run.";
pub const MAX_EVENTS: u32 = 16_000;
pub const TRACE_BYTES: usize = 16 * 1024 * 1024;

pub fn hex_id(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn approved(model: &str) -> bool {
    matches!(model, "qwen3.5:9b" | "qwen3.5:9b-q4_K_M")
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum Suite {
    Compatibility,
    Diagnostic,
    Qualification,
}

#[derive(Serialize, Deserialize, PartialEq, Debug, Clone)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    pub suite: Suite,
    pub model: String,
    pub context: u32,
    pub configuration: String,
    pub repeats: u8,
    pub seed: u32,
}

impl Settings {
    pub fn valid(&self) -> bool {
        approved(&self.model)
            && self.context == 8192
            && matches!(self.configuration.as_str(), "baseline" | "heldout")
            && (1..=5).contains(&self.repeats)
            && self.seed <= i32::MAX as u32
            && (self.suite == Suite::Qualification
                || (self.repeats == 1 && self.seed == 313 && self.configuration == "baseline"))
    }

    pub fn label(&self) -> &str {
        match self.suite {
            Suite::Diagnostic => "diagnostic",
            Suite::Compatibility => "compatibility",
            Suite::Qualification => &self.configuration,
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
pub struct Health {
    v: u8,
    platform: String,
    python: String,
    cpu_pct: Option<f64>,
    system: Option<System>,
    gpu: Option<Gpu>,
    ollama: Option<Ollama>,
    error: Option<String>,
    commit: String,
    model: String,
    digest: String,
    contexts: Vec<u32>,
    suites: Vec<Suite>,
    pub latest: Option<Run>,
}

impl Health {
    pub fn valid(&self) -> bool {
        self.v == 1
            && approved(&self.model)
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
fn public(value: &Value, restricted: bool, depth: u8) -> bool {
    if depth > 16 {
        return false;
    }
    match value {
        Value::Object(map) => map.iter().all(|(key, v)| {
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
            ) && !(key == "thinking" && v != false)
                && !(restricted
                    && !v.is_null()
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
                && public(v, restricted, depth + 1)
        }),
        Value::Array(items) => items.iter().all(|v| public(v, restricted, depth + 1)),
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
            || !public(d, run.settings.configuration == "heldout", 0)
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
                    && serde_json::from_value::<Suite>(d["suite"].clone()).ok()
                        == Some(run.settings.suite)
                    && if run.settings.suite == Suite::Compatibility {
                        d["digest"].is_null()
                    } else {
                        d["digest"].as_str().is_some_and(|id| hex_id(id, 64))
                    }
            }
            "run_completed" => {
                run.terminal()
                    && self.seq == run.last_seq
                    && d["status"] == run.status
                    && d["error"].as_str() == run.error.as_deref()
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
                d["tag"] == run.settings.model
                    && d["context"] == run.settings.context
                    && d["digest"].as_str().is_some_and(|id| hex_id(id, 64))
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
            || !public(r, s.configuration == "heldout", 0)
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
                    || model["thinking"] != false
                    || model["quantization"] != "Q4_K_M"
                    || !model["digest"].as_str().is_some_and(|d| hex_id(d, 64))))
            || (succeeded
                && (model.is_null()
                    || !self.events.iter().any(|e| {
                        e.kind == "model_identity" && e.data["digest"] == model["digest"]
                    })
                    || !self
                        .events
                        .iter()
                        .any(|e| e.kind == "environment_validated")
                    || !self.events.iter().any(|e| e.kind == "generation_completed")))
        {
            return Err(INVALID);
        }
        if s.suite == Suite::Qualification {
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
        } else if r["ok"] != succeeded
            || (succeeded && !diagnostic_evidence(&r["checks"], s.context))
        {
            return Err(INVALID);
        }
        Ok(())
    }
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
