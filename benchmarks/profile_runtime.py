"""Time synthetic PRIME stages from either checkout without changing production code."""

import argparse
import asyncio
import json
import platform
from collections import Counter
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from inspect import iscoroutinefunction
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from benchmarks.cases import Case, cases
from benchmarks.fixtures import FixtureModel
from benchmarks.run import _grade, _prepare
from violett.prime import brain, context, knowledge, memory, work
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController, CognitiveState
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.knowledge_search import LocalSearch
from violett.prime.memory import Note, VaultMemory
from violett.prime.types import BrainRequest, EventKind
from violett.prime.work import SQLiteWorkStore


@dataclass
class Trace:
    calls: Counter[str] = field(default_factory=Counter)
    ns: Counter[str] = field(default_factory=Counter)

    def record(self, stage: str, start: int) -> None:
        self.ns[stage] += perf_counter_ns() - start
        self.calls[stage] += 1


def _wrap(stack: ExitStack, trace: Trace, owner: object, name: str, label: str) -> None:
    original = getattr(owner, name, None)
    if original is None:
        return

    def timed(*args: Any, **kwargs: Any) -> Any:
        start = perf_counter_ns()
        try:
            return original(*args, **kwargs)
        finally:
            trace.record(label, start)

    async def awaited(*args: Any, **kwargs: Any) -> Any:
        start = perf_counter_ns()
        try:
            return await original(*args, **kwargs)
        finally:
            trace.record(label, start)

    stack.enter_context(
        patch.object(owner, name, awaited if iscoroutinefunction(original) else timed)
    )


@contextmanager
def _instrument(trace: Trace) -> Generator[None, None, None]:
    """Small inclusive timers only on measured turns, never fixture setup or grading."""
    with ExitStack() as stack:
        # Limit JSON timing to checkpoint and event writes in this module.
        codec = SimpleNamespace(loads=json.loads, dumps=json.dumps)
        stack.enter_context(patch.object(work, "json", codec))
        for obj, names, stage in (
            (brain, ("retrieve",), "context.total"),
            (brain, ("for_round",), "context.round"),
            (context, ("_priorities", "_compress", "_build"), "context.compile"),
            (brain, ("check_fresh",), "freshness"),
            (VaultMemory, ("revision",), "vault.revision"),
            (VaultMemory, ("snapshot",), "vault.snapshot"),
            (VaultMemory, ("retrieve",), "vault.retrieve"),
            (VaultMemory, ("_read",), "vault.scan"),
            (memory, ("_read_notes",), "vault.scan"),
            (knowledge, ("_read_notes",), "vault.scan"),
            (memory, ("_parse",), "vault.parse"),
            (KnowledgeMemory, ("revision",), "knowledge.revision"),
            (KnowledgeMemory, ("retrieve",), "knowledge.retrieve"),
            (KnowledgeMemory, ("snapshot",), "knowledge.snapshot"),
            (KnowledgeMemory, ("_connect",), "knowledge.connect"),
            (LocalSearch, ("score",), "knowledge.rank"),
            (SQLiteWorkStore, ("_connect",), "work.connect"),
            (SQLiteWorkStore, ("save",), "work.save"),
            (SQLiteWorkStore, ("recent", "pending", "get", "events"), "work.read"),
            (work, ("asdict",), "work.asdict"),
            (codec, ("dumps",), "work.json"),
            (CognitiveController, ("select", "limit", "before_round"), "policy"),
            (CognitiveState, ("progress", "instruction"), "policy"),
        ):
            for name in names:
                _wrap(stack, trace, obj, name, stage)
        yield


async def _sample(case: Case, *, warm: bool, reviewed: bool) -> Trace:
    with TemporaryDirectory() as directory:
        model = FixtureModel(case.name)
        host, token, published, _ = await _prepare(Path(directory), case, model)
        request = BrainRequest(case.question, case.project)
        user = host.deps.sessions.authenticate(token)
        adapter = host.deps.memory
        assert isinstance(adapter, VaultMemory)
        if reviewed:
            roots = {name: Path(directory).resolve() / name for name in ("east", "west")}
            layered = KnowledgeMemory(roots, vault=adapter)
            for i in range(16):
                note = Note(f"fixture{i}", "fact", f"Reference {i}", "test", case.project)
                await layered.propose(user, note)
                await layered.approve(user, note.id)
            gateway = project_gateway(("east", "west"), layered, host.deps.store)
            host = brain.PrimeBrain(replace(host.deps, memory=layered, actions=gateway))
            adapter = layered
        if warm:
            await adapter.revision(user, request)
            await adapter.retrieve(user, request)
            host.deps.store.recent(user, request)
        trace = Trace()
        parts = []
        reply = None
        with _instrument(trace):
            start = perf_counter_ns()
            cpu = process_time_ns()
            async for event in host.stream(token, request):
                if event.kind is EventKind.DELTA:
                    parts.append(event.text)
                if event.response:
                    reply = event.response
            trace.record("wall", start)
            trace.ns["cpu"] = process_time_ns() - cpu
            trace.calls["cpu"] = 1
        if reply is None:
            raise RuntimeError("Stream ended without a response")
        job = host.inspect(token, reply.task_id)
        failures, _ = _grade(case, model, job, reply, "".join(parts))
        if failures or published:
            raise RuntimeError(f"{case.name} failed: {failures}")
        trace.calls["model_rounds"] = job.metrics.model_rounds
        trace.calls["tool_rounds"] = job.metrics.tool_rounds
        trace.calls["input_tokens"] = job.metrics.input_tokens
        trace.calls["output_tokens"] = job.metrics.output_tokens
        # Measure a separate read of the completed timeline, outside turn latency.
        start = perf_counter_ns()
        events = host.deps.store.events(user, reply.task_id)
        trace.record("replay", start)
        trace.calls["events_replayed"] = len(events)
        await host.shutdown()
        return trace


def _summarize(samples: list[Trace]) -> dict[str, Any]:
    stages = sorted({stage for row in samples for stage in row.ns})
    timings = {}
    for stage in stages:
        ms = sorted(s.ns[stage] / 1e6 for s in samples)
        timings[stage] = {
            "median_ms": round(median(ms), 5),
            "p95_ms": round(ms[ceil(0.95 * len(ms)) - 1], 5),
            "total_ms": round(sum(ms), 4),
        }
    return {
        "turns": len(samples),
        "calls": dict(sum((s.calls for s in samples), Counter[str]())),
        "timings": timings,
    }


async def profile(repeats: int) -> dict[str, object]:
    if not 1 <= repeats <= 30:
        raise ValueError("Choose one to thirty repetitions")
    probes = tuple(cases())
    east = next(case for case in probes if case.name == "east")
    reports: dict[str, list[Trace]] = {}
    trials: dict[str, list[dict[str, object]]] = {}
    for repeat in range(repeats):
        for warm in (bool(repeat % 2), not bool(repeat % 2)):
            for reviewed in (False, True):
                name = ("knowledge" if reviewed else "smoke") + ("_warm" if warm else "_cold")
                run = [
                    await _sample(case, warm=warm, reviewed=reviewed)
                    for case in ((east,) if reviewed else probes)
                ]
                reports.setdefault(name, []).extend(run)
                trials.setdefault(name, []).append(_summarize(run)["timings"]["wall"])
    return {
        "repeats": repeats,
        "python": platform.python_version(),
        "platform": platform.system(),
        "provider": "offline fixtures",
        "workloads": {name: _summarize(rows) for name, rows in reports.items()},
        "runs": trials,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(profile(args.repeats))
    print(json.dumps(report, indent=None if args.json else 2, sort_keys=True))


if __name__ == "__main__":
    main()
