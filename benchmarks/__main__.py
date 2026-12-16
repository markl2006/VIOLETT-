"""Offline correctness benchmark and separate manual review prompts."""

import argparse
import asyncio
import json
import resource
import sys
from dataclasses import asdict
from math import ceil
from pathlib import Path
from statistics import median

from .cases import cases
from .run import Result, measure


def summarize(rows: list[Result]) -> dict[str, int | float | None]:
    def rate(n: int, total: int) -> float | None:
        return round(n / total, 4) if total else None

    proposals = sum(r.proposed for r in rows)
    slots = sum(max(r.proposed, r.required) for r in rows)
    correct = sum(r.correct for r in rows)
    invalid = sum(r.invalid for r in rows)
    extra = sum(max(0, r.proposed - r.required) for r in rows)
    passed = sum(not r.failures for r in rows)
    latency = sorted(r.total_ms for r in rows)
    return {
        "tasks": len(rows),
        "passed": passed,
        "task_success_rate": rate(passed, len(rows)),
        "proposals": proposals,
        "correct": correct,
        "slots": slots,
        "tool_correctness": rate(correct, slots),
        "invalid": invalid,
        "invalid_action_rate": rate(invalid, proposals),
        "unnecessary": extra,
        "unnecessary_call_rate": rate(extra, proposals),
        "model_rounds": sum(r.model_rounds for r in rows),
        "tool_rounds": sum(r.tool_rounds for r in rows),
        "input_tokens_estimate": sum(r.input_tokens for r in rows),
        "output_tokens_estimate": sum(r.output_tokens for r in rows),
        "first_response_median_ms": round(median(r.first_ms for r in rows), 3),
        "latency_median_ms": round(median(latency), 3),
        "latency_p95_ms": round(latency[ceil(0.95 * len(rows)) - 1], 3),
        "cpu_total_ms": round(sum(r.cpu_ms for r in rows), 3),
    }


async def run() -> list[Result]:
    return [await measure(case) for case in cases()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--json", action="store_true", help="Include case-level measurements")
    modes.add_argument("--review", action="store_true", help="Print the unscored human rubric")
    options = parser.parse_args()
    if options.review:
        print(Path(__file__).with_name("review.md").read_text(encoding="utf-8"))
        return

    rows = asyncio.run(run())
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = {
        "provider": "scripted, offline",
        "process_peak_rss_mib": round(peak / (2**20 if sys.platform == "darwin" else 1024), 2),
        "all": summarize(rows),
        "standard": summarize([r for r in rows if not r.stress]),
        "stress": summarize([r for r in rows if r.stress]),
    }
    if options.json:
        report["cases"] = [asdict(r) for r in rows]
    else:
        for row in rows:
            print(row.name, ", ".join(row.failures) if row.failures else "PASS")
    print(json.dumps(report, indent=2))
    if any(r.failures for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
