"""Pinned, closed-book smoke trials. No downloads, caller-supplied prompts or tools."""

import re
import sys
from collections.abc import AsyncGenerator, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.demo import FixtureNotes
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError, ModelRouter
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    EventKind,
    Finish,
    Status,
    ToolCall,
)
from violett.prime.work import SQLiteWorkStore

from . import lab_trace, standardized
from .diagnostics import GPUReader, monitor
from .diagnostics_prime import _READY, _turn
from .local_models import Meter, Row
from .qualification import MemoryReader, _memory, _physical_memory
from .qualification_holdout import Task
from .qualification_tasks import Host, _bare

ARMS = ("bare", "full")
CONTEXT = 8192
MAX_CALLS = 2
BUDGET = Budget(context_tokens=6144, output_tokens=2048, seconds=180, max_retries=1)
# Only bounded turn failures may coexist with completed execution. Transport, host,
# scoring and inventory errors instead abort the run and keep the partial trace.
TURN_ERRORS = frozenset(
    {
        "empty_response",
        "output_limit",
        "context_limit",
        "generation_limit",
        "invalid_tool_call",
        "step_limit",
        "missing_calculation",
        "unverified_calculation",
        "missing_comparison",
        "wrong_comparison",
        "unverified_action",
        "hidden_content",
        "missing_usage",
    }
)


def protocol(suite: str, commit: str) -> Row:
    """Together with settings, verified checks and ordered rows, the immutable method."""
    if suite not in ("ifeval", "mmlu_pro") or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Invalid smoke method")
    return {
        "v": 1,
        "commit": commit,
        "adapter": standardized.manifest(suite),
        "arms": list(ARMS),
        "controller": "metacognitive",
        "tools": False,
        "retrieval": False,
        "context": CONTEXT,
        "output_tokens": BUDGET.output_tokens,
        "input_bound_bytes": BUDGET.context_tokens,
        "output_byte_policy": "remaining_output_tokens_per_call",
        "bare_max_calls": 1,
        "max_calls": MAX_CALLS,
        "seconds": BUDGET.seconds,
        "temperature": None,  # provider defaults are not explicit sampling controls
        "top_p": None,
        "thinking": False,
        "order": "paired-alternating",
    }


def schedule(suite: str, repeats: int) -> Iterator[tuple[int, standardized.Case, str]]:
    if type(repeats) is not int or not 1 <= repeats <= 3:
        raise ValueError("Invalid smoke trial count")
    cases = standardized.load(suite)
    if len(cases) != 4 or len({c.task for c in cases}) != 4:
        raise ValueError("Unexpected smoke sample")
    for i in range(repeats):
        for j, case in enumerate(cases):
            for arm in ARMS if (i + j) % 2 == 0 else ARMS[::-1]:
                yield i + 1, case, arm


@contextmanager
def _isolated() -> Iterator[Host]:
    # Fresh stores on every turn. No account history, grants, notes, reviewed
    # procedures, board, action implementations or prior benchmark examples.
    with TemporaryDirectory() as root:
        sessions = TestSessions(("lab", "peer"))
        key = sessions.issue("lab")
        try:
            yield Host(
                BrainDependencies(
                    sessions=sessions,
                    store=SQLiteWorkStore(provision(Path(root), sessions)),
                    memory=FixtureNotes({}),
                    router=ModelRouter(()),
                    actions=ActionGateway((), {}),
                    budget=BUDGET,
                    controller=MetacognitivePolicy(),
                    observe_stage=lab_trace.stage,
                ),
                key,
            )
        finally:
            sessions.revoke(key)


class _ClosedMeter(Meter):
    reject_proposals = True

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        if prompt.tools or prompt.definitions or prompt.requested:
            raise ModelError("inconsistent_tool_policy")
        if len(self.inputs) >= MAX_CALLS:
            raise ModelError("generation_limit")
        if len(self.inputs) != len(self.rounds) or any(
            r.output_tokens is None for r in self.rounds
        ):
            raise ModelError("missing_usage")
        remaining = BUDGET.output_tokens - sum(r.output_tokens or 0 for r in self.rounds)
        if budget.output_tokens != remaining or budget.context_tokens != BUDGET.context_tokens:
            raise ModelError("inconsistent_budget")
        async with aclosing(super().stream(prompt, budget)) as parts:
            async for part in parts:
                yield part

    def calls(self) -> list[Row]:
        # Preserve failed attempts. A missing finish is not a zero-cost generation.
        calls: list[Row] = []
        for i in range(len(self.inputs)):
            completed = i < len(self.rounds)
            fields = asdict(self.rounds[i] if completed else Finish("unknown"))
            del fields["reason"]
            calls.append({"completed": completed, **fields})
        return calls


async def _full(host: Host, meter: _ClosedMeter, prompt: str) -> tuple[BrainResponse, Row]:
    brain = PrimeBrain(replace(host.deps, router=ModelRouter((meter,))))
    try:
        reply = None
        meter.started = perf_counter_ns()
        async with aclosing(brain.stream(host.key, BrainRequest(prompt))) as events:
            async for event in events:
                if event.kind == EventKind.DELTA and event.text and meter.visible is None:
                    meter.visible = perf_counter_ns() - meter.started
                if event.response:
                    reply = event.response
        if reply is None:
            raise ModelError("incomplete_response")
        return reply, meter.report()
    finally:
        await brain.shutdown()


async def _measure(provider: OllamaProvider, case: standardized.Case, arm: str) -> Row:
    with _isolated() as host:
        meter = _ClosedMeter(provider)
        if arm == "bare":
            reply = await _bare(host, Task(case.task, case.prompt), meter)
            timing = meter.report()
        else:
            reply, timing = await _full(host, meter, case.prompt)
            # PRIME treats an all-whitespace answer as incomplete. Distinguish a
            # finished but empty response from an interrupted provider stream.
            if (
                reply.error == "incomplete_response"
                and meter.rounds
                and len(meter.rounds) == len(meter.inputs)
            ):
                reply = replace(reply, error="empty_response")
    lab_trace.response(reply, timing)
    scores: Row = {"strict": None, "loose": None, "correct": None}
    if reply.status == Status.SUCCEEDED:
        if not meter.rounds or len(meter.inputs) != len(meter.rounds):
            raise ModelError("incomplete_response")
        with lab_trace.grading():
            scores = case.score(reply.text)
    elif reply.error and reply.error not in TURN_ERRORS:
        raise ModelError(reply.error)
    return {
        "status": reply.status,
        "error": reply.error,
        "scores": scores,
        "elapsed_ns": timing["elapsed_ns"],
        "first_token_ns": meter.first,
        "first_visible_ns": meter.visible,
        "calls": meter.calls(),
    }


async def evaluate(
    provider: OllamaProvider,
    digest: str,
    *,
    commit: str,
    suite: str,
    repeats: int,
    live: bool,
    sample: GPUReader | None = None,
    memory: MemoryReader | None = None,
) -> Row:
    """Only the pinned worker selects live inputs. Tests must replace all three readers."""
    method = protocol(suite, commit)
    trials = list(schedule(suite, repeats))
    injected = provider.transport is not None or sample is not None or memory is not None
    if injected and (memory is None or provider.transport is None or sample is None):
        raise ModelError("complete_fixture_required")
    if not injected and sys.platform != "win32":
        raise ModelError("windows_required")
    if provider.context != CONTEXT or provider.model not in ("qwen3.5:9b", "qwen3.5:9b-q4_K_M"):
        raise ModelError("invalid_model_tag_or_context")

    read_ram = memory or _physical_memory
    checks: Row = {}
    rows = []
    utc = datetime.now(UTC).isoformat()
    async with monitor(
        provider, digest, checks, live=live, quantization="Q4_K_M", sample=sample, exclusive=True
    ) as verify:
        checks["system_before"] = _memory(read_ram)

        async def snapshot(when: str) -> Row:
            reading = await verify()
            ram = _memory(read_ram)
            if ram["total_bytes"] != checks["system_before"]["total_bytes"]:
                raise ModelError("system_memory_changed")
            result = {"system": ram, "gpu": reading["gpu"], "provider": reading["after"]}
            lab_trace.resources(result, when)
            return result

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
            checks["resident"] = await snapshot("after")
            lab_trace.probe(checks["warmup"])
        for repeat, case, arm in trials:
            with lab_trace.task(case.task, case.prompt, arm, repeat, restricted=True):
                before = await snapshot("before")
                observation = await _measure(provider, case, arm)
                after = await snapshot("after")
                if turn := lab_trace.current_turn():
                    grades = {k: v for k, v in observation["scores"].items() if v is not None}
                    turn.complete(observation, grades)
                rows.append(
                    {
                        "task": case.task,
                        "category": case.category,
                        "repeat": repeat,
                        "arm": arm,
                        "before": before,
                        "after": after,
                        **observation,
                    }
                )
    return {
        "scope": "injected" if injected else "live",
        "platform": sys.platform,
        "utc": utc,
        "complete": True,
        "checks": checks,
        "suite": suite,
        "seed": 313,  # schedule convention only, never an Ollama sampling guarantee
        "repeats": repeats,
        "manifest": method,
        "rows": rows,
    }
