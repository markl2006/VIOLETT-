"""Compare two local Ollama models on paired, exact-answer fixtures."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, aclosing, nullcontext
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns

import httpx

from violett.prime.gate import Fixture, gate, load_fixtures, score
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity, ToolCall

from .. import lab_trace
from ..diagnostics import _models
from ..local_models import _metadata

Verify = Callable[[], Awaitable[dict]]
ArmContext = Callable[[OllamaProvider], AbstractAsyncContextManager[tuple[OllamaProvider, Verify]]]

DEFAULT_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures"
HELDOUT_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_heldout"
TRAIN_FIXTURES_DIR = "benchmarks/phase_1_adapter/fixtures_train"
_URL = "http://127.0.0.1:11434"
_BUDGET = Budget(context_tokens=6144, output_tokens=2048, seconds=120)


def fixture_path(directory: str) -> Path:
    """Resolve bundled sets beside this module, independent of the worker's cwd."""
    path = Path(directory)
    if directory in (DEFAULT_FIXTURES_DIR, HELDOUT_FIXTURES_DIR, TRAIN_FIXTURES_DIR):
        return Path(__file__).with_name(path.name)
    return path


async def _answer(provider: OllamaProvider, text: str) -> str:
    prompt = Inference(
        text,
        Intent.QUESTION,
        "",
        Sensitivity.P2,
        (),
        "",
        messages=(Message("user", text),),
        think=False,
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
    provider: OllamaProvider, fixture: Fixture, arm: str, total: int
) -> tuple[str, float]:
    fields = {
        "task": fixture.id,
        "family": fixture.family,
        "arm": arm,
        "repeat": 1,
        "total": total,
        "scored": True,
    }
    lab_trace.emit("task_started", **fields, restricted=True)
    output = None
    started = perf_counter_ns()
    try:
        output = await _answer(provider, fixture.task)
    finally:
        elapsed = perf_counter_ns() - started
        error = "inference_failure"
        if output is not None:
            error = None if score(output, fixture.expected) else "incorrect_reasoning"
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
    return output, elapsed / 1_000_000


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
    fixtures = load_fixtures(fixture_path(directory))
    if not fixtures or len({f.id for f in fixtures}) != len(fixtures):
        raise ValueError("Expected a nonempty fixture set with unique IDs")

    models = {
        "baseline_model": config["baseline_model"],
        "candidate_model": config.get("candidate_model", config["baseline_model"]),
    }
    total = 2 * len(fixtures)
    traces = [{"id": f.id, "family": f.family} for f in fixtures]

    async def batch(arm: str) -> dict[str, str]:
        provider = OllamaProvider(
            _URL, models[f"{arm}_model"], allow_thinking=False, deterministic=True
        )
        context = arm_context(provider) if arm_context else nullcontext((provider, None))
        outputs = {}
        async with context as (active, check):
            for fixture, trace in zip(fixtures, traces, strict=True):
                output, elapsed = await _call(active, fixture, arm, total)
                if check is not None:
                    await check()
                if verify is not None:
                    await verify()
                outputs[fixture.id] = output
                trace[f"{arm}_latency_ms"] = elapsed
        return outputs

    baseline_outputs = await batch("baseline")
    await unload()
    candidate_outputs = await batch("candidate")

    result = gate(fixtures, lambda f: baseline_outputs[f.id], lambda f: candidate_outputs[f.id])
    for trace, scores in zip(traces, result.per_fixture, strict=True):
        trace["baseline_score"] = scores["baseline"]
        trace["candidate_score"] = scores["candidate"]

    return {
        "suite": "phase_1_adapter",
        "execution_order": "batched",
        "config": {**models, "fixtures_dir": directory},
        **models,
        "result": asdict(result),
        "traces": traces,
    }
