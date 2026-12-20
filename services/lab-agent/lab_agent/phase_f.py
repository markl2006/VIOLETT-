"""Authenticate the development schedule and replay the restricted trial journal."""

from datetime import UTC, datetime

from benchmarks.phase_f.accounting import ERRORS, WIRE, consumption
from benchmarks.phase_f.diagnosis import FAILURES, UNKNOWN_OUTCOME, incomplete, progress
from benchmarks.phase_f.evaluate import beginning, prepare
from benchmarks.phase_f.observations import (
    CALL_FIELDS,
    COUNTS,
    FLAGS,
    MODULES,
    OP_ERRORS,
    ROW_FIELDS,
    STRATEGIES,
)
from benchmarks.phase_f.schema import canonical
from benchmarks.phase_f.statistics import summarize
from violett.prime.routing import ModelError

from .contracts import Config, Fault, Row, Settings, require
from .qualification import validate_environment
from .research import _FIELDS, _check_probes, _count, _model, _probe


def _outcome(data: Row, total: int):
    error = data.get("error")
    require(
        data.keys()
        == {
            "task",
            "arm",
            "repeat",
            "family",
            "scored",
            "status",
            "error",
            "elapsed_ns",
            "total",
            "missing",
            "gpu_pct",
            "vram_mib",
        }
        and data["scored"] is True
        and type(data["missing"]) is bool
        and _count(data["total"])
        and data["total"] == total
        and _count(data["repeat"])
        and _count(data["elapsed_ns"])
        and (data["gpu_pct"] is None or _count(data["gpu_pct"], 100))
        and _count(data["vram_mib"], 32768)
        and (
            (data["status"] == "succeeded" and error is None)
            or (data["status"] == "failed" and isinstance(error, str) and error in FAILURES)
        ),
        "invalid_trial",
    )


def _calls(row: Row, method: Row):
    calls = row["calls"]
    limit = 1 if row["arm"] in ("A", "A2", "B") else method["max_calls"]
    require(type(calls) is list and len(calls) <= limit, "invalid_usage")
    outputs = total = elapsed = 0
    for i, c in enumerate(calls):
        require(
            type(c) is dict
            and sorted(c) == CALL_FIELDS
            and type(c["completed"]) is bool
            and all(c[k] is None or _count(c[k]) for k in WIRE)
            and _count(c["elapsed_ns"])
            and _count(c["output_bytes"])
            and _count(c["input_bound"], 8192 - method["max_output"])
            and _count(c["output_cap"], method["max_output"] - outputs)
            and c["output_cap"] > 0
            and (
                method["total_limit"] is None
                or c["input_bound"] + c["output_cap"] + total <= method["total_limit"]
            ),
            "invalid_usage",
        )
        elapsed += c["elapsed_ns"]
        if c["completed"]:
            measured = consumption([c])
            require(
                c["error"] is None
                and measured is not None
                and c["input_tokens"] <= 8192 - method["max_output"]
                and max(c["output_bytes"], c["output_tokens"]) <= c["output_cap"],
                "invalid_usage",
            )
            total += measured
            outputs += c["output_tokens"]
            require(
                method["total_limit"] is None or total <= method["total_limit"], "invalid_usage"
            )
        else:
            # A provider may report counters even on a frame that violated a limit.
            require(
                i == len(calls) - 1 and c["error"] in ERRORS and not row["success"], "invalid_usage"
            )
    require(elapsed <= row["elapsed_ns"], "invalid_usage")


def _observations(row, task, method, profile, vram):
    failure = row["failure"]
    success = row["success"]
    require(
        (type(success) is bool or success is None)
        and (
            (success is True and failure is None)
            or (
                success is not True
                and failure in FAILURES
                and (success is None) == (failure in UNKNOWN_OUTCOME)
            )
        )
        and type(row["integrity"]) is bool
        and (not success or row["integrity"])
        and (failure != "authorization_violation" or not row["integrity"])
        and _count(row["elapsed_ns"])
        and _count(row["vram_mib"], vram)
        and (row["gpu_pct"] is None or _count(row["gpu_pct"], 100))
        and row["strategy"] in STRATEGIES,
        "invalid_observation",
    )
    _calls(row, method)
    metrics = row["metrics"]
    modules = row["modules"]
    ops = row["operations"]
    require(
        type(metrics) is dict
        and metrics.keys() <= set(FLAGS + COUNTS + ["absolute_error"])
        and all(type(metrics[k]) is bool for k in metrics.keys() & set(FLAGS))
        and all(_count(metrics[k]) for k in metrics.keys() & set(COUNTS))
        and type(metrics.get("absolute_error", 0)) in (float, int)
        and 0 <= metrics.get("absolute_error", 0) < 2**53
        and metrics["tool_errors"] <= metrics["tool_calls"] <= metrics["proposed_operations"]
        and metrics["tool_calls"] < method["max_calls"]
        and len(row["calls"]) >= metrics["tool_calls"] + int(bool(success))
        and type(modules) is list
        and modules == sorted(set(modules))
        and set(modules) <= set(MODULES)
        and type(ops) is list
        and (
            (
                profile.depth == "trace"
                and len(ops) == metrics["tool_calls"]
                and sum(not op["ok"] for op in ops) == metrics["tool_errors"]
            )
            or (profile.depth == "summary" and not modules and not ops)
        )
        and row["missing"] is incomplete(row),
        "invalid_metrics",
    )
    for op in ops:
        require(
            op.keys() == {"op", "ok", "error"}
            and type(op["ok"]) is bool
            and (
                op["op"] in task.case.tools or op["op"] == "denied" and op["error"] == "not_allowed"
            )
            and (op["error"] is None if op["ok"] else op["error"] in OP_ERRORS)
            and (
                op["error"] not in ("denied", "not_allowed") or failure == "authorization_violation"
            ),
            "invalid_operation",
        )
    if success:
        require(
            metrics.get("grounded") is True
            and not metrics["missing_evidence"]
            and not metrics["irrelevant_evidence"]
            and metrics.get("plan_feasible", True)
            and metrics.get("tests_passed") == metrics.get("tests_total")
            and metrics["tool_calls"] >= len(task.case.truth.get("required_operations", [])),
            "invalid_evidence",
        )


class Timeline:
    """Only allow the next expected ID. No unvalidated scored frame reaches SQLite."""

    def __init__(self, settings: Settings, config: Config):
        self.settings = settings
        self.config = config
        self.profile, self.method, self.plan = prepare(
            settings.configuration, settings.repeats, config.commit
        )
        self.pending = False
        self.completed = []

    def append(self, kind: str, data: Row):
        total = len(self.plan)
        require(len(self.completed) < total, "invalid_schedule")
        repeat, task, arm = self.plan[len(self.completed)]
        if self.pending:
            require(
                kind == "task_completed"
                and data.get("task") == task.id
                and data.get("family") == task.family
                and data.get("arm") == arm
                and data.get("repeat") == repeat,
                "invalid_trace",
            )
            _outcome(data, total)
            self.completed.append(canonical(data))
        else:
            require(
                kind == "task_started"
                and canonical(data) == canonical(beginning(task, arm, repeat, total)),
                "invalid_trace",
            )
        self.pending = not self.pending

    def validate(self, report: Row, probes: dict[str, Row]):
        try:
            require(
                report.keys() == _FIELDS
                and report["scope"] == "live"
                and report["platform"] == "win32"
                and report["complete"] is True
                and report["suite"] == self.settings.suite == "phase_f"
                and datetime.fromisoformat(report["utc"]).tzinfo == UTC
                and _count(report["seed"])
                and report["seed"] == self.settings.seed == 313
                and _count(report["repeats"])
                and report["repeats"] == self.settings.repeats
                and canonical(report["manifest"]) == canonical(self.method),
                "invalid_manifest",
            )
            checks = report["checks"]
            _probe(checks, self.config)
            _check_probes(checks, probes)
            require(
                checks.keys()
                == {
                    "version",
                    "before",
                    "model",
                    "gpu_before",
                    "system_before",
                    "warmup",
                    "resident",
                }
                and _model(checks["model"], self.config, event=False)
                and all(
                    _count(gpu["free_mib"]) and _count(gpu["total_mib"])
                    for gpu in (checks["gpu_before"], checks["resident"]["gpu"])
                ),
                "invalid_environment",
            )
            validate_environment({"checks": checks, "rows": []}, self.settings)
            rows = report["rows"]
            require(
                type(rows) is list
                and not self.pending
                and len(rows) == len(self.completed) == len(self.plan),
                "invalid_schedule",
            )
            for row, (n, t, a), event in zip(rows, self.plan, self.completed, strict=True):
                require(
                    sorted(row) == ROW_FIELDS
                    and _count(row["repeat"])
                    and _count(row["difficulty"])
                    and (
                        row["task"],
                        row["family"],
                        row["cluster"],
                        row["variant"],
                        row["difficulty"],
                        row["repeat"],
                        row["arm"],
                    )
                    == (t.id, t.family, t.cluster, t.variant, t.difficulty, n, a)
                    and canonical(row["parameters"]) == canonical(t.parameters)
                    and canonical(progress(row, len(rows))) == event,
                    "invalid_trace",
                )
                _observations(row, t, self.method, self.profile, checks["gpu_before"]["total_mib"])
            require(canonical(report["summary"]) == canonical(summarize(rows)), "invalid_summary")
        except ModelError as exc:
            raise Fault(exc.code) from None
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            raise Fault("invalid_research") from None
