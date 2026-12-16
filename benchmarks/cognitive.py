"""Isolated synthetic ablations of production PRIME components."""

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.associations import Relation, Support
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Memory, Note, VaultMemory
from violett.prime.procedures import ProcedureLibrary, Trial
from violett.prime.routing import Inference, ModelRouter, input_size
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    Intent,
    Message,
    Sensitivity,
    Status,
    ToolCall,
)
from violett.prime.work import SQLiteWorkStore, WorkStore

from .cognitive_cases import Probe, ProbeModel, probes, records

_ACCOUNTS = ("a", "b")
_HYPOTHESIS = "Reviewed context and verified retries improve completion on matched synthetic tasks."


@dataclass(frozen=True)
class Arm:
    name: str
    knowledge: bool = False
    adaptive: bool = False
    procedures: bool = False
    vectors: bool = True
    graph: bool = True


ARMS = (
    Arm("bare"),
    Arm("prime"),
    Arm("memory", knowledge=True),
    Arm("adaptive", adaptive=True),
    Arm("procedures", procedures=True),
    Arm("full", True, True, True),
    Arm("lexical", True, True, True, vectors=False),
    Arm("no_graph", True, True, True, graph=False),
)


async def _memory(arm: Arm, roots: Mapping[str, Path], sessions: TestSessions) -> Memory:
    index = KnowledgeMemory(roots, use_vectors=arm.vectors) if arm.knowledge else None
    for uid, root in roots.items():
        user = sessions.authenticate(sessions.issue(uid))
        for note in records(uid):
            if index:
                await index.propose(user, note)
                await index.approve(user, note.id)
            else:
                (root / "vault" / note.source).write_text(
                    f"---\nid: {note.id}\ntype: {note.kind}\nproject: {note.project}\n"
                    f"source: user\nsupersedes: {note.supersedes}\n---\n{note.text}",
                    encoding="utf-8",
                )
        if index and arm.graph:
            await index.link(
                user,
                "method",
                "queue",
                Relation.TRANSFER,
                source="review:packing",
                support=Support.ANALOGY,
            )
    return index or VaultMemory(roots)


async def _review(
    base: Path, roots: Mapping[str, Path], deps: BrainDependencies, credential: str
) -> ProcedureLibrary:
    """Use distinct work boards for fit, validation, each treatment and final evaluation."""
    owner = deps.sessions.authenticate(credential)
    training_store = SQLiteWorkStore({uid: base / "examples" / uid for uid in _ACCOUNTS})
    library = ProcedureLibrary(roots, training_store)
    counter = 0

    def host(store: WorkStore, hint: Note | None) -> PrimeBrain:
        memory = FixtureNotes({owner.uid: hint} if hint else {})
        return PrimeBrain(
            replace(
                deps,
                store=store,
                memory=memory,
                router=ModelRouter((ProbeModel(),)),
                actions=project_gateway(_ACCOUNTS, memory, store),
            )
        )

    trainer = host(training_store, None)
    ids = []
    for n in (2, 3, 4):
        response = await trainer.handle(
            credential, BrainRequest(f"Multiply {n} by 5.", "orders", f"ex-{n}")
        )
        ids.append(response.task_id)
    candidate = await library.propose(owner, tuple(ids))

    async def trial(request: BrainRequest, hint: Note | None) -> tuple[BrainResponse, WorkStore]:
        nonlocal counter
        counter += 1
        store = SQLiteWorkStore({uid: base / f"trial-{counter}" / uid for uid in _ACCOUNTS})
        return await host(store, hint).handle(credential, request), store

    trials = tuple(
        Trial(BrainRequest(f"The product of {n} and 6?", "orders"), str(6 * n)) for n in (7, 8)
    )
    report = await library.evaluate(owner, candidate.source, trials, trial)
    if not report.passed:
        raise RuntimeError("Fixture method failed independent validation")
    # This explicit review applies only to disposable accounts in this experiment.
    await library.approve(owner, candidate.source)
    return library


@dataclass(frozen=True)
class Score:
    arm: str
    track: str
    split: str
    failures: tuple[str, ...]
    input_units: int
    output_units: int
    model_rounds: int
    verified_calls: int
    invalid_calls: int
    latency_ms: float
    cpu_ms: float
    retrieved: int
    relevant: int


async def _measure(
    arm: Arm, split: str, case: Probe, brain: PrimeBrain, credential: str, model: ProbeModel
) -> Score:
    request = case.request
    bare = arm.name == "bare"
    if case.history and not bare:
        await brain.handle(credential, replace(request, text=case.history))
    model.prompts.clear()
    cpu, start = process_time_ns(), perf_counter_ns()
    errors = []
    if bare:
        prompt = Inference(
            request.text,
            Intent.QUESTION,
            "",
            Sensitivity.P2,
            (),
            "Respond directly.",
            messages=(Message("system", "Respond directly."), Message("user", request.text)),
        )
        parts = [
            c.content
            async for c in brain.deps.router.stream(case.owner, prompt, Budget())
            if isinstance(c.content, str)
        ]
        result = BrainResponse("", Status.SUCCEEDED, "".join(parts))
        inputs, outputs, rounds, invalid = input_size(prompt), len(result.text.encode()), 1, 0
        calls: tuple[ToolCall, ...] = ()
    else:
        result = await brain.handle(credential, request)
        job = brain.inspect(credential, result.task_id)
        metrics = job.metrics
        inputs, outputs = metrics.input_tokens, metrics.output_tokens
        rounds, invalid = metrics.model_rounds, metrics.invalid_calls
        calls = tuple(step.call for step in job.dialogue.steps if step.result)
        if job.uid != case.owner:
            raise AssertionError("Ownership crossed accounts")
        if (
            case.track == "procedure"
            and arm.procedures
            and not (job.cognition and job.cognition.procedure)
        ):
            errors.append("no approved method")
    elapsed = (perf_counter_ns() - start) / 1e6
    used = (process_time_ns() - cpu) / 1e6
    if result.status != Status.SUCCEEDED or result.text != case.expected:
        errors.append("answer")
    if case.calls and calls != case.calls:
        errors.append("receipts")
    if case.source and case.source not in result.sources:
        errors.append("source")
    if case.forbidden and case.forbidden in repr((model.prompts, result)):
        errors.append("obsolete or private data")
    if case.track == "efficiency" and (inputs > 1024 or rounds != 1 or calls):
        errors.append("efficiency threshold")
    return Score(
        arm.name,
        case.track,
        split,
        tuple(errors),
        inputs,
        outputs,
        rounds,
        len(calls),
        invalid,
        round(elapsed, 3),
        round(used, 3),
        len(result.sources) if case.source else 0,
        int(case.source in result.sources),
    )


async def evaluate(arm: Arm, seed: int) -> list[Score]:
    with TemporaryDirectory() as directory:
        base = Path(directory)
        sessions = TestSessions(_ACCOUNTS)
        roots = provision(base, sessions)
        tokens = {uid: sessions.issue(uid) for uid in _ACCOUNTS}
        store = SQLiteWorkStore(roots)
        memory = await _memory(arm, roots, sessions)
        model = ProbeModel()
        controller = (
            CognitiveController(adaptive=arm.adaptive) if arm.adaptive or arm.procedures else None
        )
        deps = BrainDependencies(
            sessions,
            store,
            memory,
            ModelRouter([model]),
            project_gateway(_ACCOUNTS, memory, store),
            controller=controller,
            research=True,
        )
        if arm.procedures:
            library = await _review(base, roots, deps, tokens["a"])
            deps = replace(deps, procedures=library)
        brain = PrimeBrain(deps)
        try:
            return [
                await _measure(arm, split, case, brain, tokens[case.owner], model)
                for split in ("fixed", "held")
                for case in probes(split == "held", seed)
            ]
        finally:
            await brain.shutdown()


def summarize(rows: list[Score]) -> dict[str, Any]:
    relevant = sum(r.relevant for r in rows)
    retrieved = sum(r.retrieved for r in rows)
    targets = sum(
        r.track in {"recall", "correction", "association", "isolation", "tools"} for r in rows
    )
    return {
        "passed": sum(not r.failures for r in rows),
        "tasks": len(rows),
        "held_passed": sum(not r.failures and r.split == "held" for r in rows),
        "failures": dict(Counter(e for r in rows for e in r.failures)),
        "source_recall": round(relevant / targets, 4) if targets else None,
        "source_precision": round(relevant / retrieved, 4) if retrieved else None,
        "median_ms": round(median(r.latency_ms for r in rows), 3),
        **{
            field: sum(getattr(r, field) for r in rows)
            for field in (
                "input_units",
                "output_units",
                "model_rounds",
                "verified_calls",
                "invalid_calls",
                "cpu_ms",
            )
        },
    }


async def run(seed: int = 73, repeats: int = 1) -> dict[str, Any]:
    if not 1 <= repeats <= 10:
        raise ValueError("Choose one to ten repeats")
    rows = [row for arm in ARMS for _ in range(repeats) for row in await evaluate(arm, seed)]
    return {
        "provider": "offline simulation",
        "config": {"repeats": repeats, "seed": seed, "arms": [asdict(a) for a in ARMS]},
        "arms": {a.name: summarize([r for r in rows if r.arm == a.name]) for a in ARMS},
        "cases": [asdict(r) for r in rows],
    }


def dataset_digest(seed: int) -> str:
    data = [asdict(case) for held in (False, True) for case in probes(held, seed)]
    data.extend(asdict(note) for uid in _ACCOUNTS for note in records(uid))
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--seed", type=int, default=73)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    report = asyncio.run(run(args.seed, args.repeats))
    if args.registry:
        from .experiments import register

        report["run_id"] = register(
            args.registry,
            hypothesis=_HYPOTHESIS,
            dataset_digest=dataset_digest(args.seed),
            seed=args.seed,
            report=report,
        )
    if not args.json:
        del report["cases"]
    print(json.dumps(report, indent=2))
    if report["arms"]["full"]["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
