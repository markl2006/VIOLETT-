"""Compare two local Ollama models on paired, exact-answer fixtures."""

import asyncio
import json
import os
import re
import sys
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, aclosing, nullcontext
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

import httpx

from violett.prime.gate import Fixture, gate, score
from violett.prime.gate import load_fixtures as load_gate_fixtures
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity, ToolCall

from .. import lab_trace
from ..diagnostics import _models
from ..local_models import _metadata
from . import generators

Verify = Callable[[], Awaitable[dict]]
ArmContext = Callable[[OllamaProvider], AbstractAsyncContextManager[tuple[OllamaProvider, Verify]]]

DEFAULT_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures"
HELDOUT_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_heldout"
HELDOUT_EXT_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_heldout_ext"
HELDOUT_CALIBRATED_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_heldout_calibrated"
TRAIN_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train"
TRAIN_V2_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train_v2"
TRAIN_V3_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train_v3"
TRAIN_V4_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train_v4"
TRAIN_V5_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train_v5"
TRAIN_V6_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train_v6"
_URL = "http://127.0.0.1:11434"
CONTEXT = 65536
_BUDGET = Budget(context_tokens=16384, output_tokens=49152, seconds=1800)
MODEL_ERROR = re.compile(r"model_error:[a-zA-Z0-9_.-]{1,128}")


def fixture_path(directory: str) -> Path:
    """Resolve bundled sets beside this module, independent of the worker's cwd."""
    path = Path(directory)
    if directory in (
        DEFAULT_FIXTURES_DIR,
        HELDOUT_FIXTURES_DIR,
        HELDOUT_EXT_FIXTURES_DIR,
        HELDOUT_CALIBRATED_FIXTURES_DIR,
        TRAIN_FIXTURES_DIR,
        TRAIN_V2_FIXTURES_DIR,
        TRAIN_V3_FIXTURES_DIR,
        TRAIN_V4_FIXTURES_DIR,
        TRAIN_V5_FIXTURES_DIR,
        TRAIN_V6_FIXTURES_DIR,
    ):
        return Path(__file__).with_name(path.name)
    return path


def calibrated_paths(directory: Path) -> list[Path]:
    """Keep checkpoint JSON out of both the fingerprint and the scored pairs."""
    caches = {generators.cache_name(family) for family in generators.FAMILIES}
    return sorted(path for path in directory.glob("*.json") if path.name not in caches)


def load_fixtures(directory: str | Path) -> list[Fixture]:
    source = Path(directory)
    if source.name != Path(HELDOUT_CALIBRATED_FIXTURES_DIR).name:
        return load_gate_fixtures(source)
    return [Fixture(**json.loads(path.read_bytes())) for path in calibrated_paths(source)]


async def _answer(provider: OllamaProvider, text: str) -> str:
    prompt = Inference(
        text,
        Intent.QUESTION,
        "",
        Sensitivity.P2,
        (),
        "",
        messages=(Message("user", text),),
        think=True,
    )
    parts = []
    finish = None
    async with aclosing(provider.stream(prompt, _BUDGET)) as stream:
        async for part in stream:
            if finish is not None:
                raise ModelError("provider_protocol")
            if isinstance(part, ToolCall):
                raise ModelError("invalid_tool_call")
            if isinstance(part, Finish):
                finish = part
            elif isinstance(part, str):
                parts.append(part)
            else:
                raise ModelError("provider_protocol")
    if finish is None or finish.reason != "stop":
        raise ModelError("incomplete_response")
    return "".join(parts)


async def _call(
    provider: OllamaProvider,
    fixture: Fixture,
    arm: str,
    total: int,
    *,
    trace: dict | None = None,
    **routing: str,
) -> tuple[str, float, float]:
    fields = {
        "task": fixture.id,
        "family": fixture.family,
        "arm": arm,
        "repeat": 1,
        "total": total,
        "scored": True,
        **routing,
    }
    lab_trace.emit("task_started", **fields, restricted=True)
    error = "inference_failure"
    started = perf_counter_ns()
    try:
        output = await _answer(provider, fixture.task)
    except ModelError as exc:
        # A failed generation is a paired miss. Never put exception text in the journal.
        # A change in verified metadata is a run failure, not a bad answer.
        if getattr(provider, "verify_metadata", None) is not None and exc.code in {
            "unsupported_model",
            "unsupported_context",
            "quantization_mismatch",
            "remote_model",
            "model_identity_mismatch",
            "invalid_model",
        }:
            raise
        output, measured = "", 0.0
        error = f"model_error:{exc.code}"
        if not MODEL_ERROR.fullmatch(error):
            error = "model_error:inference_failure"
        if trace is not None:
            trace[f"{arm}_error"] = error
    else:
        measured = score(output, fixture.expected)
        error = None if measured else "incorrect_reasoning"
    finally:
        elapsed = perf_counter_ns() - started
        lab_trace.emit(
            "task_completed",
            **fields,
            status="failed" if error else "succeeded",
            error=error,
            elapsed_ns=elapsed,
            # Phase F marks observations missing when GPU telemetry is unavailable.
            missing=True,
            gpu_pct=None,
            vram_mib=None,
        )
    return output, measured, elapsed / 1_000_000


async def unload() -> None:
    """Wait for an empty local inventory. An unload acknowledgement alone is insufficient."""
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(base_url=_URL, trust_env=False, follow_redirects=False) as client,
        ):
            resident = _models(await _metadata(client, "ps"))
            if not resident:
                return
            for row in resident:
                reply = await _metadata(
                    client, "generate", model=row["name"], keep_alive=0, stream=False, think=False
                )
                if reply.get("done") is not True:
                    raise ModelError("unload_failed")
            for _ in range(50):
                if not _models(await _metadata(client, "ps")):
                    return
                await asyncio.sleep(0.1)
    except (TimeoutError, httpx.TimeoutException):
        raise ModelError("unload_failed") from None
    raise ModelError("unload_failed")


async def evaluate(
    config: dict,
    *,
    verify: Verify | None = None,
    arm_context: ArmContext | None = None,
) -> dict:
    """Run two sequential batches and pair the answers by fixture for scoring."""
    directory = str(config.get("fixtures_dir", DEFAULT_FIXTURES_DIR))
    source = fixture_path(directory)
    fixtures = load_fixtures(source)
    if not fixtures or len({f.id for f in fixtures}) != len(fixtures):
        raise ValueError("Expected a nonempty fixture set with unique IDs")

    models = {
        "baseline_model": config["baseline_model"],
        "candidate_model": config.get("candidate_model", config["baseline_model"]),
    }
    traces, baseline, candidate = await _batches(
        models, fixtures, source, verify=verify, arm_context=arm_context, between=unload
    )
    return _report(models, directory, fixtures, traces, baseline, candidate)


def benchmark_provider(tag: str) -> OllamaProvider:
    return OllamaProvider(_URL, tag, context=CONTEXT, allow_thinking=True, deterministic=True)


def check_provider(active: OllamaProvider, requested: str) -> None:
    # The Agent may resolve a bare name to :latest, never retag a pinned model.
    if active.model != requested and (":" in requested or active.model != requested + ":latest"):
        raise ModelError("invalid_model")
    if not active.allow_thinking or not active.deterministic or active.context != CONTEXT:
        raise ModelError("invalid_provider")


async def _batches(
    models: dict,
    fixtures: list[Fixture],
    source: Path,
    *,
    arm_context: ArmContext | None,
    between: Callable[[], Awaitable[None]] | None,
    verify: Verify | None = None,
    extra_calls: int = 0,
) -> tuple[list[dict], dict[str, str], dict[str, str]]:
    total = 2 * len(fixtures) + extra_calls
    traces = [{"id": f.id, "family": f.family} for f in fixtures]
    # Stdout is reserved for worker frames. Never let print fall back to it.
    debug = sys.stderr if os.environ.get("VIOLETT_DEBUG_RAW") == "1" else None

    async def batch(arm: str) -> dict[str, str]:
        requested = models[f"{arm}_model"]
        provider = benchmark_provider(requested)
        context = arm_context(provider) if arm_context else nullcontext((provider, None))
        outputs = {}
        async with context as (active, check):
            check_provider(active, requested)
            if debug is not None:
                print(
                    f"phase_1_adapter batch arm={arm} model={active.model} "
                    f"fixtures_dir={source.resolve()}",
                    file=debug,
                    flush=True,
                )
            for fixture, trace in zip(fixtures, traces, strict=True):
                output, measured, elapsed = await _call(active, fixture, arm, total, trace=trace)
                if debug is not None:
                    # A fixture ID can refer to different tasks in different checkouts.
                    print(
                        f"phase_1_adapter arm={arm} model={active.model} fixture={fixture.id!r} "
                        f"task_sha256={sha256(fixture.task.encode()).hexdigest()} "
                        f"output={output!r} score={measured}",
                        file=debug,
                        flush=True,
                    )
                if check is not None:
                    await check()
                if verify is not None:
                    await verify()
                outputs[fixture.id] = output
                trace[f"{arm}_latency_ms"] = elapsed
                trace[f"{arm}_score"] = measured
        return outputs

    baseline_outputs = await batch("baseline")
    if between is not None:
        await between()
    candidate_outputs = await batch("candidate")
    return traces, baseline_outputs, candidate_outputs


def _report(
    models: dict,
    directory: str,
    fixtures: list[Fixture],
    traces: list[dict],
    baseline_outputs: dict[str, str],
    candidate_outputs: dict[str, str],
) -> dict:
    result = gate(
        fixtures,
        baseline_fn=lambda f: baseline_outputs[f.id],
        candidate_fn=lambda f: candidate_outputs[f.id],
    )
    # Refuse a report if aggregation disagrees with the scores observed during inference.
    for trace, scores in zip(traces, result.per_fixture, strict=True):
        if (
            trace["id"] != scores["id"]
            or trace["baseline_score"] != scores["baseline"]
            or trace["candidate_score"] != scores["candidate"]
        ):
            raise ModelError("invalid_adapter_report")

    return {
        "suite": "phase_1_adapter",
        "execution_order": "batched",
        "config": {**models, "fixtures_dir": directory},
        **models,
        "result": asdict(result),
        "traces": traces,
    }
