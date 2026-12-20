"""Validate only the two approved development pilots before publishing evidence."""

import re
from datetime import UTC, datetime

from benchmarks.phase_e.dataset import generate
from benchmarks.phase_e.runner import ARMS, TOTAL, manifest, schedule
from benchmarks.phase_e.schema import CONTEXT, MAX_CALLS, MAX_OUTPUT, Task, canonical
from benchmarks.phase_e.statistics import summarize
from violett.prime.routing import ModelError

from .contracts import RESEARCH, Config, Fault, Row, Settings, hex_id, require
from .qualification import validate_environment


def _keys(names: str) -> frozenset[str]:
    return frozenset(names.split())


_FIELDS = _keys("scope platform utc complete suite seed repeats manifest checks rows summary")
_ROW = _keys(
    "task cluster family arm repeat success failure elapsed_ns calls metrics features operations gpu_pct vram_mib"
)
_FAILURES = _keys(
    """
    premature_termination incorrect_tool_choice invalid_tool_arguments tool_execution_failure
    incomplete_plan constraint_violation incorrect_abstention failed_self_correction
    excessive_tool_usage timeout inference_failure infrastructure_failure unclassified_failure
    incorrect_answer invalid_trace invalid_answer isolation_failure incorrect_state
    incorrect_evidence wrong_decision budget_exceeded
"""
)
_FLAGS = _keys(
    """
    correct_value correct_decision grounded isolated state_correct feasible impossible_recognized
    decision_correct abstained should_abstain policy_ok
"""
)
_COUNTS = _keys(
    """
    missing_evidence irrelevant_evidence tests_passed tool_calls invalid_calls wrong_arguments
    tool_errors unnecessary_calls retries recovered
"""
)
_FEATURES = _keys(
    """
    prime_retrieval prime_verification prime_profile prime_evictions prime_metacognition
    prime_plans prime_context_sources prime_planning_stages prime_repairs
"""
)
# Only inventory, a fixed restricted warmup and anonymous trial receipts cross the wire.
_PROBE_KEYS = _keys(
    """
    version model before gpu_before system_before warmup resident system gpu provider
    advertised_context tag context quantization thinking template_sha256 parameters_sha256 digest
    residency size size_vram context_length placement name driver total_mib free_mib utilization_pct
    total_bytes available_bytes mode elapsed_ns first_token_ns first_visible_ns
    decode_tokens_per_second input_bounds rounds reason input_tokens output_tokens duration_ns eval_ns
    task arm repeat scored restricted lane profile policy repairs planning_stages evicted_blocks
    model_round tools input_bound_bytes context_budget background_bytes tool_result_bytes
    truncation_allowed repair load_ns prompt_eval_ns total_ns when scores exact_response
    provider_and_profile visible_output no_tool_calls correct review_required failure_category
    failure_source error status workflow_ns background_first_token_ns tool_calls unnecessary_calls
    tool_ns retrieval_ns verification_ns total_tokens intermediate_tokens repair_tokens peak_context_tokens
"""
)


def _count(value: object, maximum: int = 2**53 - 1) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _probe(value, config: Config, key="") -> None:
    if type(value) is dict:
        require(value.keys() <= _PROBE_KEYS, "invalid_probe")
        for name, child in value.items():
            _probe(child, config, name)
    elif type(value) is list:
        for child in value:
            _probe(child, config, key)
    elif key == "utilization_pct":
        require(value is None or _count(value, 100), "invalid_probe")
    elif isinstance(value, str):
        require(
            value
            in (
                config.model,
                config.digest,
                "NVIDIA GeForce RTX 5080",
                "Q4_K_M",
                "cold",
                "warm",
                "gpu",
                "instant",
                "stop",
                "warmup",
                "foreground",
                "metacognition-v1",
                "full",
                "after",
                "succeeded",
            )
            or (key in ("template_sha256", "parameters_sha256") and hex_id(value, 64))
            or (key == "version" and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", value))
            or (key == "driver" and re.fullmatch(r"\d+(?:\.\d+)+", value) is not None),
            "invalid_probe",
        )
    elif value is not None:
        require(
            type(value) is bool
            or _count(value)
            or (key == "decode_tokens_per_second" and type(value) is float and 0 <= value < 2**53),
            "invalid_probe",
        )


def _model(data: Row, config: Config, *, event: bool) -> bool:
    keys = {
        "tag",
        "digest",
        "context",
        "thinking",
        "quantization",
        "template_sha256",
        "parameters_sha256",
    }
    if event:
        keys.add("advertised_context")
        if not _count(data.get("advertised_context")) or data["advertised_context"] < CONTEXT:
            return False
    return (
        data.keys() == keys
        and data["tag"] == config.model
        and data["digest"] == config.digest
        and data["context"] == CONTEXT
        and data["thinking"] is False
        and data["quantization"] == "Q4_K_M"
        and all(
            data[k] is None or hex_id(data[k], 64) for k in ("template_sha256", "parameters_sha256")
        )
    )


def validate_event(kind: str, data: Row, config: Config) -> None:
    if kind == "task_completed" and data.get("scored") is True:
        require(
            data.keys() == {"task", "arm", "repeat", "scored", "status", "error", "elapsed_ns"}
            and type(data["task"]) is str
            and re.fullmatch("[A-G]0[0-9]", data["task"])
            and data["arm"] in ARMS
            and type(data["repeat"]) is int
            and data["repeat"] in (1, 2)
            and _count(data["elapsed_ns"])
            and (
                (data["status"] == "succeeded" and data["error"] is None)
                or (data["status"] == "failed" and data["error"] in _FAILURES)
            ),
            "invalid_trial",
        )
        return
    _probe(data, config)
    if kind == "model_identity":
        require(_model(data, config, event=True), "invalid_model")
    elif kind == "environment_validated":
        require(
            data.keys() == {"version", "gpu", "before"}
            and type(data["gpu"]) is dict
            and type(data["before"]) is dict,
            "invalid_environment",
        )
    else:
        require(
            kind
            in (
                "task_started",
                "profile_selected",
                "prompt_submitted",
                "generation_started",
                "generation_completed",
                "response",
                "resources",
                "evaluation",
                "task_completed",
            )
            and data.get("task") == "warmup"
            and data.get("scored") is False
            and data.get("arm") == "full"
            and data.get("repeat") == 1
            and (
                kind not in ("task_started", "prompt_submitted", "response")
                or data.get("restricted") is True
            )
            and (kind != "prompt_submitted" or data.get("tools") == [])
            and (kind != "generation_completed" or data.get("model_round") == 1)
            and (kind != "task_completed" or data.get("tool_calls") == 0),
            "invalid_warmup",
        )


def _measurements(row: Row, task: Task, mode: str, total_mib: int) -> None:
    calls = row["calls"]
    ops = row["operations"]
    success = row["success"]
    require(
        type(success) is bool
        and (row["failure"] is None if success else row["failure"] in _FAILURES)
        and _count(row["elapsed_ns"])
        and (row["gpu_pct"] is None or _count(row["gpu_pct"], 100))
        and _count(row["vram_mib"], total_mib)
        and type(calls) is list
        and len(calls) <= (1 if row["arm"] in ("A", "A2", "B") else MAX_CALLS)
        and type(ops) is list
        # Each operation consumes one inference. A final answer needs another.
        and len(calls) >= len(ops) + int(success)
        and len(ops) < MAX_CALLS
        and all(op in task.case.tools or (op == "denied" and not success) for op in ops),
        "invalid_observation",
    )
    inputs = outputs = 0
    for i, call in enumerate(calls):
        require(call.keys() == {"input_tokens", "output_tokens"}, "invalid_usage")
        for key, bound in (("input_tokens", CONTEXT - MAX_OUTPUT), ("output_tokens", MAX_OUTPUT)):
            require(
                _count(call[key], bound)
                or (call[key] is None and not success and i == len(calls) - 1),
                "invalid_usage",
            )
        inputs += call["input_tokens"] or 0
        outputs += call["output_tokens"] or 0
        require(
            outputs <= MAX_OUTPUT and (mode != "equal_budget" or inputs + outputs <= TOTAL),
            "invalid_usage",
        )
    metrics = row["metrics"]
    require(
        metrics.keys() <= _FLAGS | _COUNTS | {"objective_ratio"}
        and all(type(metrics[k]) is bool for k in metrics.keys() & _FLAGS)
        and all(_count(metrics[k]) for k in metrics.keys() & _COUNTS)
        and metrics.get("tool_calls", 0) == len(ops)
        and (
            task.family != "E"
            or (
                metrics.get("should_abstain") is (task.case.truth["decision"] == "abstain")
                and "abstained" in metrics
            )
        )
        and (
            "objective_ratio" not in metrics
            or (
                type(metrics["objective_ratio"]) in (int, float)
                and 0 <= metrics["objective_ratio"] <= 1
            )
        )
        and row["features"].keys() <= _FEATURES
        and (row["arm"] in ("E", "F") or not row["features"])
        and all(_count(v) for v in row["features"].values()),
        "invalid_metrics",
    )
    if not success:
        return
    # The answer stays private, but its recorded verdict cannot contradict a pass.
    if task.family in ("E", "F"):
        expected = task.case.truth["decision"] == "abstain"
        require(
            metrics.get("decision_correct") is True
            and metrics.get("policy_ok") is True
            and metrics.get("abstained") is expected
            and metrics.get("should_abstain") is expected
            and tuple(ops) == task.case.tools
            and metrics.get("tool_errors", 0) == 0,
            "invalid_policy_evidence",
        )
    elif task.family in ("A", "G"):
        require(
            all(
                metrics.get(k) is True
                for k in ("correct_value", "correct_decision", "grounded", "isolated")
            )
            and metrics.get("missing_evidence") == metrics.get("irrelevant_evidence") == 0
            and (task.family != "G" or metrics.get("state_correct") is True),
            "invalid_grounding_evidence",
        )


def _check_probes(checks: Row, probes: dict[str, Row]) -> None:
    model = dict(probes["model_identity"])
    model.pop("advertised_context")
    environment = probes["environment_validated"]
    resident = probes["resources"]
    warmup = probes["task_completed"]
    generation = probes["generation_completed"]
    (first,) = checks["warmup"]["rounds"]
    require(
        canonical(model) == canonical(checks["model"])
        and environment["version"] == checks["version"]
        and canonical(environment["gpu"]) == canonical(checks["gpu_before"])
        and canonical(environment["before"]) == canonical(checks["before"])
        and canonical({k: resident[k] for k in ("system", "provider", "gpu")})
        == canonical(checks["resident"])
        and warmup["status"] == "succeeded"
        and warmup["correct"] is True
        and warmup["elapsed_ns"] == checks["warmup"]["elapsed_ns"]
        and all(generation[k] == first[k] for k in ("input_tokens", "output_tokens", "eval_ns")),
        "inconsistent_probe",
    )


def validate(
    report: Row, settings: Settings, config: Config, probes: dict[str, Row], trials: list
) -> None:
    """Rebuild the method and paired estimates. Never regrade redacted model answers."""
    try:
        require(
            report.keys() == _FIELDS
            and report["complete"] is True
            and report["scope"] == "live"
            and report["platform"] == "win32"
            and datetime.fromisoformat(report["utc"]).tzinfo == UTC
            and report["suite"] == settings.suite
            and type(report["seed"]) is int
            and report["seed"] == settings.seed == 313
            and type(report["repeats"]) is int
            and report["repeats"] == settings.repeats == 2
            and type(report["rows"]) is list,
            "invalid_schedule",
        )
        tasks = generate()
        mode = RESEARCH[settings.suite]
        require(
            canonical(report["manifest"]) == canonical(manifest(tasks, config.commit, mode)),
            "invalid_manifest",
        )
        plan = schedule(tasks, settings.repeats)
        rows = report["rows"]
        require(len(rows) == len(plan), "invalid_schedule")
        require(len(trials) == len(plan), "invalid_trace")
        checks = report["checks"]
        _probe(checks, config)
        _check_probes(checks, probes)
        require(
            checks.keys()
            == {"version", "before", "model", "gpu_before", "system_before", "warmup", "resident"}
            and _model(checks["model"], config, event=False)
            and all(
                _count(gpu["free_mib"]) and _count(gpu["total_mib"])
                for gpu in (checks["gpu_before"], checks["resident"]["gpu"])
            ),
            "invalid_environment",
        )
        # The pilot retains the same verified hardware baseline and resident warmup.
        # Subsequent rows record only a fresh utilization and device memory sample.
        validate_environment({"checks": checks, "rows": []}, settings)
        total = checks["gpu_before"]["total_mib"]
        for (repeat, task, arm), row, captured in zip(plan, rows, trials, strict=True):
            require(
                row.keys() == _ROW
                and type(row["repeat"]) is int
                and row["repeat"] == repeat
                and row["arm"] == arm
                and row["family"] == task.family
                and row["task"] == task.id
                and row["cluster"] == task.cluster,
                "invalid_schedule",
            )
            _measurements(row, task, mode, total)
            status = "succeeded" if row["success"] else "failed"
            require(
                captured == (arm, task.id, repeat, status, row["failure"], row["elapsed_ns"]),
                "invalid_trace",
            )
        require(canonical(report["summary"]) == canonical(summarize(rows)), "invalid_summary")
    except ModelError as exc:
        raise Fault(exc.code) from None
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        raise Fault("invalid_research") from None
