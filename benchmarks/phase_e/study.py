"""Custodian-only batch execution and analysis. No route from Lab to the final partition."""

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from violett.prime.ollama import OllamaProvider

from .dataset import generate
from .evaluate import evaluate
from .runner import manifest, schedule
from .schema import MAX_CALLS, MAX_OUTPUT, canonical
from .statistics import summarize


def _usage_ok(row: dict, mode: str) -> bool:
    calls = row["calls"]
    if not 1 <= len(calls) <= MAX_CALLS:
        return False
    used = generated = 0
    for call in calls:
        for key, bound in (("input_tokens", 6144), ("output_tokens", MAX_OUTPUT)):
            value = call[key]
            if type(value) is not int or not 0 <= value <= bound:
                return False
            used += value
        generated += call["output_tokens"]
    return generated > 0 and generated <= MAX_OUTPUT and (mode != "equal_budget" or used <= 8192)


def analyze(reports: list[dict], lock: dict) -> dict:
    """Require one complete registered collection before testing the primary hypothesis."""
    count = lock["batches"]
    if not reports or len(reports) != count or lock["baseline"] not in ("C", "D"):
        raise ValueError("incomplete study")
    expected = manifest(generate(), lock["revision"], lock["mode"])
    expected.update(stage="final", split="heldout", batches=count, seed_hash=lock["seed_hash"])
    if (lock["generator"], lock["scorer"], lock["repeats"]) != (
        expected["generator"],
        expected["scorer"],
        2,
    ):
        raise ValueError("unregistered method")
    # Same family layout across splits. Do not regenerate final problems at analysis time.
    plan = schedule(generate(), 2)
    rows, fingerprints = [], set()
    evidence_ok = True
    hardware = None
    for batch, report in enumerate(reports):
        method = report["manifest"]
        checks = report["checks"]
        identity = checks["model"]
        hardware_key = (checks["version"], checks["gpu_before"]["driver"], canonical(identity))
        if hardware is None:
            hardware = hardware_key
        if (
            report["scope"] != "live"
            or report["platform"] != "win32"
            or report["complete"] is not True
            or report["suite"] != "assistant_final"
            or report["seed"] != 313
            or report["repeats"] != 2
            or identity["digest"] != lock["digest"]
            or identity["tag"] != lock["model"]
            or identity["context"] != 8192
            or identity["quantization"] != "Q4_K_M"
            or hardware != hardware_key
            or not re.fullmatch("[0-9a-f]{64}", method["dataset"])
            or method["dataset"] in fingerprints
            or method != {**expected, "dataset": method["dataset"], "batch": batch}
        ):
            raise ValueError("mixed or duplicate study conditions")
        fingerprints.add(method["dataset"])
        for (repeat, task, arm), row in zip(plan, report["rows"], strict=True):
            if (row["task"], row["cluster"], row["family"], row["arm"], row["repeat"]) != (
                f"{batch}-{task.id}",
                f"{batch}-{task.cluster}",
                task.family,
                arm,
                repeat,
            ):
                raise ValueError("wrong trial coordinates")
            if (
                not _usage_ok(row, lock["mode"])
                or row["success"] != (row["failure"] is None)
                or row["failure"] in ("missing_trial", "infrastructure_failure")
                or type(row["gpu_pct"]) is not int
                or not 0 <= row["gpu_pct"] <= 100
                or type(row["vram_mib"]) is not int
                or not 0 < row["vram_mib"] <= 16384
            ):
                evidence_ok = False
            rows.append(row)
    stats = summarize(rows, baseline=lock["baseline"])
    primary = stats["contrasts"][lock["baseline"]]
    return {
        "summary": stats,
        "evidence_complete": evidence_ok,
        "thresholds_met": (
            lock["mode"] == "practical"
            and evidence_ok
            and stats["aa_ok"]
            and stats["integrity"]["F"]
            and primary["low"] > 0
            and primary["difference"] >= 0.05
            and primary["adjusted_p"] < 0.05
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path, help="Reviewed registration outside the repository")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--analyze", action="store_true")
    choice.add_argument("--validation", action="store_true")
    choice.add_argument("--final-batch", type=int)
    parser.add_argument("--seed-file", type=Path, help="Custodian file of exactly 32 raw bytes")
    args = parser.parse_args()
    lock = json.loads(args.lock.read_text(encoding="utf-8-sig"))
    folder = args.lock.resolve().parent
    if folder.is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("use a private folder outside this checkout")
    if (
        type(lock["batches"]) is not int
        or not 1 <= lock["batches"] <= 10000
        or lock["baseline"] not in ("C", "D")
        or lock["repeats"] != 2
        or not re.fullmatch("[0-9a-f]{64}", lock["seed_hash"])
    ):
        parser.error("a complete registration is required")
    if args.analyze:
        reports = [
            json.loads((folder / f"batch-{i}.json").read_text(encoding="utf-8"))
            for i in range(lock["batches"])
        ]
        print(canonical(analyze(reports, lock)))
        return
    if sys.platform != "win32" or (args.final_batch is None) != (args.seed_file is None):
        parser.error("Windows required. Supply a protected seed only for a registered final batch.")
    # Reuse the Agent's pin and clean-checkout verification, including untracked files.
    from lab_agent.contracts import Config
    from lab_agent.supervisor import verify_checkout

    config = Config(lock["revision"], lock["digest"], lock["model"])
    verify_checkout(config)
    provider = OllamaProvider("http://127.0.0.1:11434", config.model)
    frozen = None
    destination = folder / "validation.json"
    if args.final_batch is not None:
        if args.seed_file.stat().st_size != 32:
            parser.error("expected 32 raw bytes")
        frozen = (lock, args.seed_file.read_bytes(), args.final_batch)
        destination = folder / f"batch-{args.final_batch}.json"
    # A creation failure or interrupted attempt cannot be silently overwritten.
    with destination.open("x", encoding="utf-8") as output:
        report = asyncio.run(
            evaluate(
                provider,
                config.digest,
                commit=config.commit,
                mode=lock["mode"],
                partition="heldout" if frozen else "validation",
                live=True,
                frozen=frozen,
            )
        )
        verify_checkout(config)
        output.write(canonical(report))


if __name__ == "__main__":
    main()
