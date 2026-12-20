"""Bounded pilot on the reviewed Windows worker, or on a complete injected fixture."""

import json
import re
import sys
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256

import httpx

from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError

from .. import lab_trace
from ..diagnostics import GPUReader, monitor
from ..diagnostics_prime import _READY, _turn
from ..landscape import _isolated
from ..qualification import MemoryReader, _memory, _physical_memory
from .dataset import PILOT_SEED, generate, final_batch
from .runner import MODES, manifest, schedule, trial
from .schema import CONTEXT, GENERATOR
from .statistics import summarize


def _seed(task: str, arm: str, repeat: int) -> int:
    """31 bits, independent of execution order. Check the full batch for collisions."""
    key = f"{GENERATOR}/{task}/{arm}/{repeat}".encode()
    return int.from_bytes(sha256(key).digest()[:4], "big") >> 1


class _Sampling(httpx.AsyncBaseTransport):
    """Decorate only this trial's chat bodies. The outer evaluation owns the transport."""

    def __init__(self, transport: httpx.AsyncBaseTransport, seed: int):
        self.transport = transport
        self.seed = seed

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/chat":
            body = json.loads(await request.aread())
            body["options"].update(temperature=0.2, top_p=0.9, seed=self.seed)
            headers = request.headers.copy()
            headers.pop("Content-Length", None)
            request = httpx.Request(
                "POST", request.url, headers=headers, json=body, extensions=request.extensions
            )
        return await self.transport.handle_async_request(request)


async def evaluate(
    provider: OllamaProvider,
    digest: str,
    *,
    commit: str,
    live: bool,
    mode: str = "practical",
    repeats: int = 2,
    sample: GPUReader | None = None,
    memory: MemoryReader | None = None,
    partition: str = "development",
    frozen: tuple[dict, bytes, int] | None = None,
) -> dict:
    injected = provider.transport is not None or sample is not None or memory is not None
    if injected and (provider.transport is None or sample is None or memory is None):
        raise ModelError("complete_fixture_required")
    if not injected and sys.platform != "win32":
        raise ModelError("windows_required")
    if provider.context != CONTEXT or provider.model not in ("qwen3.5:9b", "qwen3.5:9b-q4_K_M"):
        raise ModelError("invalid_model_tag_or_context")
    if (
        mode not in MODES
        or type(repeats) is not int
        or repeats != 2
        or type(commit) is not str
        or not re.fullmatch("[0-9a-f]{40}", commit)
    ):
        raise ModelError("invalid_pilot_settings")

    baseline = None
    stage = "pilot" if partition == "development" else "validation"
    if partition == "heldout" and frozen is not None:
        lock, secret_seed, batch = frozen
        if (
            injected
            or not live
            or lock.get("digest") != digest
            or lock.get("model") != provider.model
            or lock.get("mode") != mode
            or lock.get("repeats") != repeats
            or type(lock.get("batches")) is not int
            or not 1 <= lock["batches"] <= 10000
        ):
            raise ModelError("invalid_final_lock")
        stage = "final"
        items = final_batch(secret_seed, batch, lock=lock, revision=commit)
        tasks = [replace(t, id=f"{batch}-{t.id}", cluster=f"{batch}-{t.cluster}") for t in items]
        baseline = lock["baseline"]
    elif frozen is None:
        tasks = generate() if partition == "development" else generate(partition)
    else:
        raise ModelError("invalid_partition")
    method = manifest(tasks, commit, mode)
    method["stage"] = stage
    if baseline:
        method.update(batch=batch, batches=lock["batches"], seed_hash=lock["seed_hash"])
    trials = schedule(tasks, repeats, PILOT_SEED)
    seeds = [_seed(task.id, arm, repeat) for repeat, task, arm in trials]
    if not seeds or len(set(seeds)) != len(seeds):
        raise ModelError("invalid_pilot_schedule")
    read_ram = memory if memory is not None else _physical_memory
    checks: dict = {}
    rows = []
    utc = datetime.now(UTC).isoformat()
    async with monitor(
        provider, digest, checks, live=live, quantization="Q4_K_M", sample=sample, exclusive=True
    ) as verify:
        checks["system_before"] = _memory(read_ram)

        async def snapshot() -> dict:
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
            if provider.transport is not None
            else httpx.AsyncHTTPTransport(trust_env=False)
        )
        async with connection as transport:
            for (repeat, task, arm), seed in zip(trials, seeds, strict=True):
                await snapshot()
                sampled = replace(provider, transport=_Sampling(transport, seed))
                # Suppress even accidental per-generation or tool observations.
                with lab_trace.capture(lambda *_: None):
                    row = await trial(sampled, task, arm, repeat, mode)
                gpu = (await snapshot())["gpu"]
                if (row["task"], row["arm"], row["repeat"]) != (task.id, arm, repeat):
                    raise ModelError("invalid_pilot_coordinate")
                rows.append(
                    {
                        **row,
                        "gpu_pct": gpu["utilization_pct"],
                        "vram_mib": gpu["total_mib"] - gpu["free_mib"],
                    }
                )
                lab_trace.emit(
                    "task_completed",
                    task=task.id,
                    arm=arm,
                    repeat=repeat,
                    status="succeeded" if row["success"] else "failed",
                    error=row["failure"],
                    elapsed_ns=row["elapsed_ns"],
                    scored=True,
                )

    return {
        "scope": "injected" if injected else "live",
        "platform": sys.platform,
        "utc": utc,
        "complete": True,
        "checks": checks,
        "suite": ("assistant_pilot" if mode == "practical" else "assistant_matched")
        if stage == "pilot"
        else "assistant_" + stage,
        "seed": PILOT_SEED,
        "repeats": repeats,
        "manifest": method,
        "rows": rows,
        "summary": summarize(rows, baseline=baseline),
    }
