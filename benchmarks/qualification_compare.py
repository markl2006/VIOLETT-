"""Summarize local qualification files. Only compare complete, matched schedules."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from .local_models import Row
from .qualification_holdout import THREAD
from .qualification_review import _read, validate
from .qualification_tasks import ARMS


def _conditions(report: Row) -> tuple[object, ...]:
    checks = report["checks"]
    gpu = checks["gpu_before"]
    model = checks["model"]
    return (
        report["scope"],
        report["platform"],
        report["prompts_sha256"],
        report["seed"],
        report["repeats"],
        checks["version"],
        gpu["name"],
        gpu["driver"],
        gpu["total_mib"],
        tuple(
            model[k]
            for k in (
                "tag",
                "digest",
                "quantization",
                "context",
                "thinking",
                "template_sha256",
                "parameters_sha256",
            )
        ),
        [(r["arm"], r["repeat"], r["task"]) for r in report["rows"]],
    )


def summarize(report: Row) -> Row:
    """Use a fixed output vocabulary. Keep missing results distinct from false answers."""
    rows = validate(report)
    result: Row = {}
    for arm in ARMS:
        trials = [r for (a, _, _), r in rows.items() if a == arm]
        result[arm] = {
            "succeeded": sum(r["status"] == "succeeded" for r in trials),
            "attempts": len(trials),
        }
        for metric in (
            "recall",
            "multistep",
            "tool_selection",
            "answer_correct",
            "instruction_following",
            "abstention",
            "unsupported_answer",
        ):
            scored = [r[metric] for r in trials if type(r.get(metric)) is bool]
            if scored:
                result[arm][metric] = {"true": sum(scored), "scored": len(scored)}
        result[arm]["chat_board_calls"] = sum(
            r["verified_calls"].count("project_state") for r in trials if r["task"] in THREAD
        )
    return {"scope": report["scope"], "suite": report.get("suite", "baseline"), "arms": result}


def compare(before: Row, after: Row) -> Row:
    old = summarize(before)
    new = summarize(after)
    if _conditions(before) != _conditions(after):
        raise ValueError("Unmatched request schedule or runtime")
    return {"before": old, "after": new}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path, nargs="?")
    args = parser.parse_args(argv)
    try:
        before = _read(args.before)
        print(json.dumps(compare(before, _read(args.after)) if args.after else summarize(before)))
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        parser.error(
            "Check complete qualification files, prompt sets, order, seed and runtime match"
        )


if __name__ == "__main__":
    main()
