"""Pinned development-only pilot with the existing qualification and device boundary."""

import sys
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime

import httpx

from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError

from .. import lab_trace
from ..diagnostics import monitor
from ..diagnostics_prime import _READY, _turn
from ..landscape import _isolated
from ..phase_e.evaluate import _Sampling
from ..qualification import _memory, _physical_memory
from .adapters import INSTRUCTIONS
from .diagnosis import incomplete, progress
from .protocol import DEFAULT, Profile, manifest, schedule, trial_seed
from .runner import _trial
from .schema import CONTEXT, PILOT_SEED
from .statistics import summarize


def prepare(configuration, repeats, commit):
    from .tasks import generate

    profile = Profile.parse(configuration, repeats)
    tasks = profile.select(generate())
    method = manifest(profile, tasks, commit, INSTRUCTIONS)
    return profile, method, schedule(profile, tasks, repeats)


def beginning(task, arm, repeat, total):
    return {
        "task": task.id,
        "family": task.family,
        "arm": arm,
        "repeat": repeat,
        "total": total,
        "restricted": True,
        "scored": True,
    }


async def evaluate(
    provider: OllamaProvider,
    digest: str,
    *,
    commit: str,
    live: bool,
    configuration=DEFAULT,
    repeats=1,
    sample=None,
    memory=None,
):
    return await _conduct(
        provider,
        digest,
        live=live,
        repeats=repeats,
        sample=sample,
        memory=memory,
        prepared=prepare(configuration, repeats, commit),
    )


async def _conduct(provider, digest, *, live, repeats, sample, memory, prepared):
    injected = provider.transport is not None or sample is not None or memory is not None
    if injected and (provider.transport is None or sample is None or memory is None):
        raise ModelError("complete_fixture_required")
    if not injected and sys.platform != "win32":
        raise ModelError("windows_required")
    if (
        live is not True
        or provider.context != CONTEXT
        or provider.allow_thinking
        or provider.model not in ("qwen3.5:9b", "qwen3.5:9b-q4_K_M")
    ):
        raise ModelError("invalid_configuration")
    profile, method, plan = prepared
    checks = {}
    rows = []
    read_ram = memory or _physical_memory
    utc = datetime.now(UTC).isoformat()
    async with monitor(
        provider, digest, checks, live=live, quantization="Q4_K_M", sample=sample, exclusive=True
    ) as verify:
        checks["system_before"] = _memory(read_ram)

        async def snapshot():
            reading = await verify()
            ram = _memory(read_ram)
            if ram["total_bytes"] != checks["system_before"]["total_bytes"]:
                raise ModelError("system_memory_changed")
            return {"system": ram, "gpu": reading["gpu"], "provider": reading["after"]}

        with (
            _isolated() as host,
            lab_trace.task(
                "warmup",
                _READY.text,
                "full",
                scored=False,
                restricted=True,
                residency=checks["before"]["residency"],
            ),
        ):
            checks["warmup"] = await _turn(host.deps, host.key, provider, _READY, "READY")
            checks["resident"] = await snapshot()
            lab_trace.resources(checks["resident"], "after")
            lab_trace.probe(checks["warmup"])

        connection = (
            nullcontext(provider.transport)
            if injected
            else httpx.AsyncHTTPTransport(trust_env=False)
        )
        async with connection as transport:
            for repeat, task, arm in plan:
                await snapshot()
                lab_trace.emit("task_started", **beginning(task, arm, repeat, len(plan)))
                sampled = replace(
                    provider, transport=_Sampling(transport, trial_seed(task.id, arm, repeat))
                )
                with lab_trace.capture(lambda *_: None):
                    row = await _trial(sampled, task, arm, repeat, profile, split=method["split"])
                gpu = (await snapshot())["gpu"]
                row.update(
                    gpu_pct=gpu["utilization_pct"], vram_mib=gpu["total_mib"] - gpu["free_mib"]
                )
                row["missing"] = incomplete(row)
                rows.append(row)
                lab_trace.emit("task_completed", **progress(row, len(plan)))
    return {
        "scope": "injected" if injected else "live",
        "platform": sys.platform,
        "utc": utc,
        "complete": True,
        "checks": checks,
        "suite": "phase_f",
        "seed": PILOT_SEED,
        "repeats": repeats,
        "manifest": method,
        "rows": rows,
        "summary": summarize(rows),
    }
