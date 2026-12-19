"""Distinguish a finished qualification schedule from its measured outcomes."""

from collections import defaultdict

from benchmarks.diagnostics import _reconcile
from benchmarks.qualification import _summary
from benchmarks.qualification_review import validate
from benchmarks.qualification_tasks import ARMS
from violett.prime.routing import ModelError

from .contracts import Fault, Row, Settings, require

POSITIVE = (
    "answer_correct",
    "instruction_following",
    "recall",
    "tool_selection",
    "multistep",
    "source_grounded",
    "abstention",
)
NEGATIVE = ("unsupported_answer", "incorrect_claim")


def validate_environment(report: Row, settings: Settings) -> None:
    checks = report["checks"]
    initial = checks["gpu_before"]
    total = checks["system_before"]["total_bytes"]
    require(
        initial["name"] == "NVIDIA GeForce RTX 5080"
        and initial["driver"]
        and 15000 <= initial["total_mib"] <= 16384
        and 0 < initial["free_mib"] <= initial["total_mib"]
        and 0 < checks["system_before"]["available_bytes"] <= total
        and checks["version"]
        and checks["warmup"]["mode"] == "instant"
        and checks["warmup"]["rounds"],
        "invalid_environment",
    )
    _reconcile(checks["before"], initial)

    def check(snapshot: Row) -> None:
        placement = snapshot["provider"]
        gpu = snapshot["gpu"]
        require(
            placement["context_length"] == settings.context
            and placement["size"] == placement["size_vram"] > 0
            and 0 < gpu["free_mib"] <= gpu["total_mib"]
            and snapshot["system"]["total_bytes"] == total
            and 0 < snapshot["system"]["available_bytes"] <= total,
            "invalid_environment",
        )
        _reconcile(placement, gpu, initial)

    check(checks["resident"])
    probes = report["interruption"] if settings.suite == "qualification" else []
    if settings.suite == "qualification":
        require(len(probes) == settings.repeats, "invalid_interruption")
    for index, probe in enumerate(probes, 1):
        require(
            probe["repeat"] == index
            and probe["cancelled"] is True
            and probe["idle"]["mode"] == probe["foreground"]["mode"] == "instant"
            and probe["idle"]["rounds"]
            and probe["foreground"]["rounds"],
            "invalid_interruption",
        )
    for item in (*report["rows"], *probes):
        check(item["before"])
        check(item["after"])


def completed_outcomes(report: Row, settings: Settings) -> Row:
    """Validate the exact requested trial set and its recorded summaries, without regrading."""
    try:
        require(
            report["suite"] == settings.configuration
            and type(report["seed"]) is int
            and report["seed"] == settings.seed
            and report["repeats"] == settings.repeats
            and tuple(report["arms"]) == ARMS
            and report["scheduled"] == len(report["rows"])
            and "pending" not in report
            and "error" not in report,
            "invalid_schedule",
        )
        # Shared with the comparison and blind review tools. Checks prompt hash,
        # repeat bounds, distinct coordinates and every expected arm/task combination.
        trials = validate(report)
        validate_environment(report, settings)
        groups = defaultdict(list)
        by_task = defaultdict(lambda: defaultdict(list))
        runtime_failures = misses = 0
        for (arm, _, task), row in trials.items():
            require(
                row["status"] in ("succeeded", "failed", "blocked", "cancelled")
                and all(type(row[k]) is bool for k in (*POSITIVE, *NEGATIVE) if k in row),
                "invalid_observation",
            )
            groups[arm].append(row)
            by_task[arm][task].append(row)
            if row["status"] != "succeeded":
                runtime_failures += 1
            elif any(row.get(k) is False for k in POSITIVE) or any(row.get(k) for k in NEGATIVE):
                misses += 1
        require(
            report["summary"] == {arm: _summary(rows) for arm, rows in groups.items()}
            and report["by_task"]
            == {
                arm: {task: _summary(rows) for task, rows in tasks.items()}
                for arm, tasks in by_task.items()
            },
            "invalid_summary",
        )
        return {
            "scheduled": report["scheduled"],
            "captured": len(trials),
            "runtime_successes": len(trials) - runtime_failures,
            "runtime_failures": runtime_failures,
            "evaluation_misses": misses,
        }
    except ModelError as exc:
        raise Fault(exc.code) from None
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise Fault("invalid_qualification") from None
