"""Opt-in, matched local Qwen trials. No model management, real accounts or cloud providers."""

import argparse
import asyncio
import ctypes
import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory

import httpx

from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError
from violett.prime.types import Budget, Status

from .diagnostics import GPUReader, monitor
from .diagnostics_prime import _READY, _cancel, _turn
from .local_models import Row
from .qualification_tasks import ARMS, TASKS, measure, prepare

MemoryReader = Callable[[], tuple[int, int]]


def _physical_memory() -> tuple[int, int]:
    """System-wide Windows physical memory in bytes. Keep it distinct from model memory."""
    if sys.platform != "win32":
        raise ModelError("windows_required")

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            ("total", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("remaining_fields", ctypes.c_uint64 * 5),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    kernel = ctypes.windll.kernel32
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ModelError("memory_unavailable")
    return status.total, status.available


def _memory(read: MemoryReader) -> Row:
    total, available = read()
    if type(total) is not int or type(available) is not int or not 0 < available <= total:
        raise ModelError("invalid_system_memory")
    return {"total_bytes": total, "available_bytes": available}


def _summary(rows: list[Row]) -> Row:
    metrics = (
        "answer_correct",
        "instruction_following",
        "recall",
        "tool_selection",
        "multistep",
        "unsupported_answer",
        "incorrect_claim",
        "abstention",
    )
    return {
        "attempts": len(rows),
        "succeeded": sum(r["status"] == Status.SUCCEEDED for r in rows),
        "errors": dict(
            Counter(r["error"] or r["status"] for r in rows if r["status"] != Status.SUCCEEDED)
        ),
        "scores": {
            key: {
                "true": sum(bool(r.get(key)) for r in rows),
                "scored": sum(key in r for r in rows),
            }
            for key in metrics
        },
        "medians": {
            key: median(samples)
            if (
                samples := [
                    r[key] for r in rows if r[key] is not None and r["status"] == Status.SUCCEEDED
                ]
            )
            else None
            for key in (
                "first_visible_ns",
                "elapsed_ns",
                "decode_tokens_per_second",
                "max_prompt_fraction",
                "max_context_fraction",
            )
        },
    }


async def qualify(
    provider: OllamaProvider,
    digest: str,
    *,
    live: bool,
    quantization: str = "Q4_K_M",
    seed: int = 313,
    repeats: int = 1,
    sample: GPUReader | None = None,
    memory: MemoryReader | None = None,
) -> Row:
    """A complete report records all outcomes, including incorrect answers."""
    injected = provider.transport is not None or sample is not None or memory is not None
    rows: list[Row] = []
    checks: Row = {}
    report: Row = {
        "scope": "injected" if injected else "live",
        "platform": sys.platform,
        "complete": False,
        "utc": datetime.now(UTC).isoformat(),
        "checks": checks,
        "seed": seed,
        "repeats": repeats,
        "arms": ARMS,
        "prompts_sha256": sha256(
            json.dumps([asdict(t) for t in TASKS], sort_keys=True).encode()
        ).hexdigest(),
        "rows": rows,
        "interruption": [],
    }
    try:
        if injected and (memory is None or provider.transport is None or sample is None):
            raise ModelError("complete_fixture_required")
        if type(seed) is not int or type(repeats) is not int or not 1 <= repeats <= 5:
            raise ModelError("invalid_schedule")
        if not injected and sys.platform != "win32":
            raise ModelError("windows_required")
        read_ram = memory or _physical_memory
        order = list(ARMS)
        Random(seed).shuffle(order)
        async with monitor(
            provider, digest, checks, live=live, quantization=quantization, sample=sample
        ) as verify:
            ram = _memory(read_ram)
            checks["system_before"] = ram
            budget = Budget(context_tokens=provider.context - 2048, output_tokens=2048, seconds=180)

            async def snapshot() -> Row:
                verified = await verify()
                current = _memory(read_ram)
                if current["total_bytes"] != ram["total_bytes"]:
                    raise ModelError("system_memory_changed")
                return {"system": current, "gpu": verified["gpu"], "provider": verified["after"]}

            # Exclude a verified first request from the matched warm comparisons.
            with TemporaryDirectory() as base:
                async with prepare(Path(base), "adaptive", budget) as host:
                    checks["warmup"] = await _turn(host.deps, host.key, provider, _READY, "READY")
                    checks["resident"] = await snapshot()
            for i in range(repeats):
                for arm in order:
                    with TemporaryDirectory() as base:
                        async with prepare(Path(base), arm, budget) as host:
                            for task in TASKS:
                                report["pending"] = {"arm": arm, "repeat": i + 1, "task": task.name}
                                before = await snapshot()
                                when = datetime.now(UTC).isoformat()
                                outcome = await measure(provider, host, arm, task)
                                after = await snapshot()
                                rows.append(
                                    {
                                        "repeat": i + 1,
                                        "utc": when,
                                        "before": before,
                                        "after": after,
                                        **outcome,
                                    }
                                )
                            if arm == "full":
                                report["pending"] = {
                                    "arm": arm,
                                    "repeat": i + 1,
                                    "task": "interruption",
                                }
                                idle = await _turn(host.deps, host.key, provider, _READY, "READY")
                                before = await snapshot()
                                pressure = await _cancel(host.deps, host.key, provider)
                                report["interruption"].append(
                                    {
                                        "repeat": i + 1,
                                        "idle": idle,
                                        "before": before,
                                        "after": await snapshot(),
                                        **pressure,
                                    }
                                )
                order = order[1:] + order[:1]
        report.pop("pending", None)
        report["complete"] = True
    except ModelError as exc:
        report["error"] = exc.code
    except (TimeoutError, httpx.HTTPError):
        report["error"] = "ollama_unreachable"
    except Exception:  # noqa: BLE001 - never include adapter text or private paths in errors
        report["error"] = "invalid_metadata_or_fixture"
    report["summary"] = {arm: _summary([r for r in rows if r["arm"] == arm]) for arm in ARMS}
    return report


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--digest", required=True, metavar="APPROVED_SHA256")
    parser.add_argument("--quantization", default="Q4_K_M")
    parser.add_argument("--seed", type=int, default=313)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args(argv)
    try:
        provider = OllamaProvider.from_env()
    except ValueError:
        parser.error("Configure an approved token-free loopback Ollama")
    report = asyncio.run(
        qualify(
            provider,
            args.digest,
            live=args.live,
            seed=args.seed,
            quantization=args.quantization,
            repeats=args.repeats,
        )
    )
    print(json.dumps(report, allow_nan=False))
    if not report["complete"] or any(r["status"] != Status.SUCCEEDED for r in report["rows"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
