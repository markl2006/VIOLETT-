"""Compare two local Ollama models on paired, exact-answer fixtures."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, aclosing, nullcontext
from dataclasses import asdict
from pathlib import Path
from time import perf_counter_ns

from violett.prime.gate import Fixture, gate, load_fixtures, score
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity, ToolCall

from .. import lab_trace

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
        text, Intent.QUESTION, "", Sensitivity.P2, (), "", messages=(Message("user", text),)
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


async def evaluate(
    config: dict,
    *,
    verify: Callable[[], Awaitable[dict]] | None = None,
    arm_context: Callable[[OllamaProvider], AbstractAsyncContextManager[OllamaProvider]]
    | None = None,
) -> dict:
    """Run both arms sequentially and score their saved answers with the Phase 0 gate."""
    directory = str(config.get("fixtures_dir", DEFAULT_FIXTURES_DIR))
    fixtures = load_fixtures(fixture_path(directory))
    if not fixtures or len({f.id for f in fixtures}) != len(fixtures):
        raise ValueError("Expected a nonempty fixture set with unique IDs")

    models = {
        "baseline_model": config["baseline_model"],
        "candidate_model": config.get("candidate_model", config["baseline_model"]),
    }
    baseline = OllamaProvider(_URL, models["baseline_model"])
    candidate = OllamaProvider(_URL, models["candidate_model"])
    total = 2 * len(fixtures)

    async def measure(provider: OllamaProvider, fixture: Fixture, arm: str) -> tuple[str, float]:
        # The workstation can switch and verify the resident model outside the timed call.
        context = arm_context(provider) if arm_context else nullcontext(provider)
        async with context as active:
            result = await _call(active, fixture, arm, total)
            if verify is not None:
                await verify()
            return result

    baseline_outputs, candidate_outputs = {}, {}
    traces = []
    for fixture in fixtures:
        baseline_outputs[fixture.id], baseline_ms = await measure(baseline, fixture, "baseline")
        candidate_outputs[fixture.id], candidate_ms = await measure(candidate, fixture, "candidate")
        traces.append(
            {
                "id": fixture.id,
                "family": fixture.family,
                "baseline_latency_ms": baseline_ms,
                "candidate_latency_ms": candidate_ms,
            }
        )

    result = gate(fixtures, lambda f: baseline_outputs[f.id], lambda f: candidate_outputs[f.id])
    for trace, scores in zip(traces, result.per_fixture, strict=True):
        trace["baseline_score"] = scores["baseline"]
        trace["candidate_score"] = scores["candidate"]

    return {
        "suite": "phase_1_adapter",
        "config": {**models, "fixtures_dir": directory},
        **models,
        "result": asdict(result),
        "traces": traces,
    }
