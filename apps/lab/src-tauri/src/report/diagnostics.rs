//! V1.1 metadata from qualification_trace and diagnostics_tools. Project only
//! the named observations. Never forward free-form arguments, prompts or keys.
use super::Row;
use serde::{Deserialize, Serialize};
use serde_json::Number;
use std::collections::BTreeMap;

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum FailureCode {
    InvalidToolCall,
    ProviderProtocol,
    ProviderFailed,
    IncompleteResponse,
    ProviderTimeout,
    ProviderDisconnected,
    UnsupportedModel,
    RemoteModel,
    HiddenContent,
    MissingUsage,
    InvalidArguments,
    NotAllowed,
    UnexpectedCall,
    ToolFailed,
    ToolTimeout,
    DivisionByZero,
    NoteUnavailable,
    VerificationFailed,
    UnverifiedCalculation,
    MissingCalculation,
    UngroundedInputs,
    UnexpectedAnswer,
    UnverifiedAction,
    UnverifiedToolWorkflow,
    MissingMemorySource,
    WrongProviderOrProfile,
    NoVisibleAnswer,
    OutputLimit,
    ContextLimit,
    StepLimit,
    RoundLimit,
    GenerationLimit,
    DeadlineExceeded,
    RetryLimit,
    RepeatedCall,
    Unrecognized,
}

#[derive(Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord, Clone, Copy)]
#[serde(rename_all = "snake_case")]
enum FailureCategory {
    ParserOrModel,
    ToolValidation,
    ToolExecution,
    ToolResultVerification,
    AnswerVerification,
    WorkflowVerification,
    BudgetOrPolicy,
    Unrecognized,
    ContextIntegrity,
    TurnFailed,
    MissingPromptEvidence,
    MissingAttribution,
    RecallMismatch,
    FinalAnswerMismatch,
    AbstentionMismatch,
    ToolSelection,
}

#[derive(Serialize, Deserialize)]
struct Proposal {
    model_round: usize,
    name: String,
    parser_validation: bool,
}

#[derive(Serialize, Deserialize)]
struct Candidate {
    model_round: usize,
    percent_claim_matches_expected: bool,
    percentage_present: bool,
    percentage_values_match_expected: bool,
    direction_valid: bool,
    expected_direction_present: bool,
}

#[derive(Serialize, Deserialize)]
struct ModelError {
    model_round: usize,
    code: FailureCode,
}

#[derive(Serialize, Deserialize)]
struct Step {
    name: String,
    tool_round: usize,
    schema_validation: Option<bool>,
    execution: Option<bool>,
    result_verification: Option<bool>,
    error: Option<FailureCode>,
    #[serde(skip_serializing_if = "Option::is_none")]
    operation: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    expected_operands_match: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    verified_result: Option<Number>,
}

fn known_tool(name: &str) -> bool {
    matches!(
        name,
        "add" | "search_notes" | "read_note" | "calculate" | "project_state" | "unregistered"
    )
}

impl Step {
    fn valid(&self, change: bool) -> bool {
        if !known_tool(&self.name) || !(1..=64).contains(&self.tool_round) {
            return false;
        }
        if !change || self.name != "calculate" {
            return self.operation.is_none()
                && self.expected_operands_match.is_none()
                && self.verified_result.is_none();
        }
        // An operation may have used reversed operands. Retain its measured
        // result separately from the benchmark's operand and answer checks.
        let recognized = matches!(
            self.operation.as_deref(),
            Some("add" | "subtract" | "multiply" | "divide" | "percent_change")
        );
        self.expected_operands_match.is_some()
            && (recognized || self.operation.as_deref() == Some("unrecognized"))
            && (self.verified_result.is_none()
                || (recognized
                    && self.schema_validation == Some(true)
                    && self.execution == Some(true)
                    && self.result_verification == Some(true)
                    && self.error.is_none()))
    }
}

#[derive(Serialize, Deserialize)]
pub(super) struct Diagnostics {
    proposals: Vec<Proposal>,
    candidate_checks: Vec<Candidate>,
    model_errors: Vec<ModelError>,
    steps: Vec<Step>,
    fixture_source_present: Option<bool>,
    failure_code: Option<FailureCode>,
    failure_category: Option<FailureCategory>,
    project_state_offered: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    confirmed_correction_in_prompt: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    superseded_in_prompt: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    source_attributed: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    expected_phrase_present: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    abstained: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    number_as_digit: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    number_only: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    obsolete_answer: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    verified_product: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    inferred_in_prompt: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    draft_in_prompt: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    verified_evidence_chain: Option<bool>,
}

impl Diagnostics {
    pub(super) fn valid(&self, row: &Row) -> bool {
        let change = matches!(row.task.as_str(), "multistep" | "decrease");
        let rounds = 1..=row.timing.input_bounds.len();
        self.proposals.len() <= 256
            && self.proposals.iter().all(|p| {
                rounds.contains(&p.model_round) && p.parser_validation && known_tool(&p.name)
            })
            && self.model_errors.len() <= 64
            && self
                .model_errors
                .iter()
                .all(|e| rounds.contains(&e.model_round))
            && self.candidate_checks.len() <= 64
            && self
                .candidate_checks
                .iter()
                .all(|c| change && rounds.contains(&c.model_round))
            && self.steps.len() <= 64
            && self.steps.iter().all(|step| step.valid(change))
            && self
                .steps
                .iter()
                .filter(|s| s.result_verification == Some(true))
                .map(|s| &s.name)
                .eq(row.verified_calls.iter())
    }
}

#[derive(Serialize, Deserialize, Default, PartialEq)]
struct Tools {
    proposed: usize,
    executed: usize,
    execution_failed: usize,
    verified: usize,
    invalid: u64,
}

#[derive(Serialize, Deserialize)]
struct Resources {
    max_device_used_mib: Option<u32>,
    min_available_ram_bytes: Option<u64>,
}

#[derive(Serialize, Deserialize)]
pub(super) struct DiagnosticsSummary {
    tools: Tools,
    reviewable_turns: usize,
    failure_categories: BTreeMap<FailureCategory, usize>,
    sampled_resources: Resources,
}

impl DiagnosticsSummary {
    pub(super) fn matches(&self, rows: &[&Row]) -> bool {
        let mut tools = Tools::default();
        let mut categories = BTreeMap::new();
        for row in rows {
            let Some(trace) = &row.diagnostics else {
                return false;
            };
            if let Some(category) = trace.failure_category {
                *categories.entry(category).or_insert(0) += 1;
            }
            tools.invalid += u64::from(row.invalid_calls);
            tools.proposed += trace.proposals.len();
            for step in &trace.steps {
                tools.executed += usize::from(step.execution == Some(true));
                tools.execution_failed += usize::from(step.execution == Some(false));
                tools.verified += usize::from(step.result_verification == Some(true));
            }
        }
        let samples = rows.iter().flat_map(|r| [&r.before, &r.after]);
        self.tools == tools
            && self.failure_categories == categories
            && self.reviewable_turns == rows.iter().filter(|r| r.review_text.is_some()).count()
            && self.sampled_resources.max_device_used_mib
                == samples
                    .clone()
                    .map(|s| s.gpu.total_mib - s.gpu.free_mib)
                    .max()
            && self.sampled_resources.min_available_ram_bytes
                == samples.map(|s| s.system.available_bytes).min()
    }
}
