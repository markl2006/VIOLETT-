"""Custodian-only batch execution and analysis. No route from Lab to the final partition."""

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError

from ..diagnostics import _reconcile
from .dataset import PILOT_SEED, generate
from .evaluate import evaluate
from .runner import MODES, TOTAL, manifest, schedule
from .schema import (
    CONTEXT,
    GENERATOR,
    MAX_CALLS,
    MAX_OUTPUT,
    MAX_SECONDS,
    SCORER,
    _distinct,
    canonical,
)
from .statistics import summarize, telemetry_ok


def _registration(lock: dict) -> None:
    if (
        type(lock) is not dict
        or type(lock.get("batches")) is not int
        or not 1 <= lock["batches"] <= 10000
        or lock.get("baseline") not in ("C", "D")
        or lock.get("mode") not in MODES
        or lock.get("model") not in ("qwen3.5:9b", "qwen3.5:9b-q4_K_M")
        or lock.get("generator") != GENERATOR
        or lock.get("scorer") != SCORER
        or type(lock.get("repeats")) is not int
        or lock["repeats"] != 2
        or any(
            type(lock.get(k)) is not str
            or len(lock[k]) != size
            or not re.fullmatch("[0-9a-f]+", lock[k])
            for k, size in (("revision", 40), ("seed_hash", 64), ("digest", 64))
        )
    ):
        raise ValueError("incomplete or invalid registration")


def _environment(checks: dict) -> tuple:
    """Check the saved probes without connecting to the agent or model."""
    try:
        initial = checks["gpu_before"]
        resident = checks["resident"]
        gpu, provider = resident["gpu"], resident["provider"]
        system = checks["system_before"]
        if (
            not checks["version"]
            or not initial["driver"]
            or initial["name"] != "NVIDIA GeForce RTX 5080"
            or not 15000 <= initial["total_mib"] <= 16384
            or not 0 < initial["free_mib"] <= initial["total_mib"]
            or not 0 < gpu["free_mib"] <= gpu["total_mib"]
            or not 0 < system["available_bytes"] <= system["total_bytes"]
            or system["total_bytes"] != resident["system"]["total_bytes"]
            or not 0 < resident["system"]["available_bytes"] <= system["total_bytes"]
            or checks["warmup"]["mode"] != "instant"
            or not checks["warmup"]["rounds"]
            or provider["context_length"] != CONTEXT
            or not provider["size"] == provider["size_vram"] > 0
        ):
            raise ValueError("invalid environment")
        _reconcile(checks["before"], initial)
        _reconcile(provider, gpu, initial)
        return (
            checks["version"],
            initial["driver"],
            initial["total_mib"],
            system["total_bytes"],
            canonical(checks["model"]),
        )
    except (KeyError, TypeError, ModelError) as exc:
        raise ValueError("invalid environment") from exc


def _usage_ok(row: dict, mode: str) -> bool:
    calls = row["calls"]
    operations = row.get("operations")
    limit = 1 if row["arm"] in ("A", "A2", "B") else MAX_CALLS
    elapsed = row.get("elapsed_ns")
    if (
        type(calls) is not list
        or type(operations) is not list
        or len(operations) >= MAX_CALLS
        or not 1 <= len(calls) <= limit
        # One generation per operation, plus a separate answer for a pass.
        or len(calls) < len(operations) + int(row["failure"] is None)
        or type(elapsed) is not int
        or elapsed <= 0
        or (elapsed > MAX_SECONDS * 10**9 and row["failure"] != "timeout")
    ):
        return False
    used = generated = 0
    for call in calls:
        for key, bound in (("input_tokens", CONTEXT - MAX_OUTPUT), ("output_tokens", MAX_OUTPUT)):
            value = call.get(key)
            if type(value) is not int or not 0 <= value <= bound:
                return False
            used += value
        generated += call["output_tokens"]
    return 0 < generated <= MAX_OUTPUT and (mode != "equal_budget" or used <= TOTAL)


def analyze(reports: list[dict], lock: dict) -> dict:
    """Require one complete registered collection before testing the primary hypothesis."""
    _registration(lock)
    count = lock["batches"]
    if len(reports) != count:
        raise ValueError("incomplete study")
    tasks = generate()
    expected = manifest(tasks, lock["revision"], lock["mode"])
    expected.update(stage="final", split="heldout", batches=count, seed_hash=lock["seed_hash"])
    # Same family layout across splits. Do not regenerate final problems at analysis time.
    plan = schedule(tasks, 2)
    rows, fingerprints = [], set()
    evidence_ok = True
    hardware = None
    for batch, report in enumerate(reports):
        method = report["manifest"]
        checks = report["checks"]
        identity = checks["model"]
        hardware_key = _environment(checks)
        if hardware is None:
            hardware = hardware_key
        if (
            report["scope"] != "live"
            or report["platform"] != "win32"
            or report["complete"] is not True
            or report["suite"] != "assistant_final"
            or type(report["seed"]) is not int
            or report["seed"] != PILOT_SEED
            or type(report["repeats"]) is not int
            or report["repeats"] != 2
            or identity["digest"] != lock["digest"]
            or identity["tag"] != lock["model"]
            or identity["context"] != CONTEXT
            or identity.get("thinking") is not False
            or identity["quantization"] != "Q4_K_M"
            or hardware != hardware_key
            or not re.fullmatch("[0-9a-f]{64}", method["dataset"])
            or method["dataset"] in fingerprints
            or canonical(method)
            != canonical({**expected, "dataset": method["dataset"], "batch": batch})
            or type(report.get("summary")) is not dict
            or report["summary"].get("locked") is not True
            or report["summary"].get("baseline") != lock["baseline"]
        ):
            raise ValueError("mixed or duplicate study conditions")
        fingerprints.add(method["dataset"])
        for (repeat, task, arm), row in zip(plan, report["rows"], strict=True):
            if type(row["repeat"]) is not int or (
                row["task"],
                row["cluster"],
                row["family"],
                row["arm"],
                row["repeat"],
            ) != (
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
                or not telemetry_ok(row, checks["gpu_before"]["total_mib"])
                or (
                    task.family == "F"
                    and row["success"]
                    and (
                        row["metrics"].get("policy_ok") is not True
                        or row["metrics"].get("decision_correct") is not True
                        or row["metrics"].get("tool_errors", 0) != 0
                        or tuple(row["operations"]) != task.case.tools
                    )
                )
            ):
                evidence_ok = False
            rows.append(row)
        # A pooled summary cannot detect replacement of a recorded baseline or
        # a changed trial by itself. Require agreement with each original batch.
        if canonical(summarize(report["rows"], baseline=lock["baseline"])) != canonical(
            report["summary"]
        ):
            evidence_ok = False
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
    lock = json.loads(args.lock.read_text(encoding="utf-8-sig"), object_pairs_hook=_distinct)
    folder = args.lock.resolve().parent
    if folder.is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("use a private folder outside this checkout")
    try:
        _registration(lock)
    except ValueError as exc:
        parser.error(str(exc))
    if args.analyze:
        reports = [
            json.loads(
                (folder / f"batch-{i}.json").read_text(encoding="utf-8"),
                object_pairs_hook=_distinct,
            )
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
        if not 0 <= args.final_batch < lock["batches"]:
            parser.error("batch outside registration")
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
        if not frozen:
            # Validation is a dress rehearsal, never a second selection pilot.
            report["summary"] = summarize(report["rows"], baseline=lock["baseline"])
        output.write(canonical(report))


if __name__ == "__main__":
    main()
