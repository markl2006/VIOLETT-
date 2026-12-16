"""Offline service reopen cycles in one process, with a growing temporary work store."""

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from dataclasses import asdict
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import BrainRequest, Budget, EventKind, Finish, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

from .cases import calculate, search
from .reasoning import SimulatedProvider, Trial

_ACCOUNTS = ("north", "south")


def _trials(cycles: int, seed: int) -> list[Trial]:
    rng = Random(seed)
    trials = []
    for i, batch in enumerate(rng.sample(range(10000, 90000), cycles)):
        x = batch * 10
        delta = rng.choice((-70, -40, -10, 10, 30, 60, 90))
        y = x + batch * delta // 10
        note = f"Parcel audit. Earlier {x}. Current {y}."
        if i % 3 == 0:
            trials.append(
                Trial(
                    "grounded",
                    f"Find parcel batch {batch} and calculate percentage change.",
                    f"{delta}%",
                    (search("parcel"), calculate("percent_change", x, y)),
                    note=note,
                )
            )
        elif i % 3 == 1:
            trials.append(
                Trial(
                    "lookup",
                    f"Search the parcel ledger for batch {batch}.",
                    note,
                    (search("parcel"),),
                    note=note,
                )
            )
        else:
            n = rng.randrange(21, 99)
            trials.append(
                Trial(
                    "multiply",
                    f"Calculate the product of {batch} and {n}.",
                    str(batch * n),
                    (calculate("multiply", batch, n),),
                )
            )
    return trials


class _PausedProvider(SimulatedProvider):
    """Only the first run waits for the client's pause request. No timing sleeps."""

    def __init__(self) -> None:
        super().__init__("")
        self.admitted = asyncio.Event()
        self.admitted.set()

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        await self.admitted.wait()
        async with aclosing(super().stream(prompt, budget)) as parts:
            async for part in parts:
                yield part


class _Service:
    def __init__(self, base: Path) -> None:
        self.notes: dict[str, Note] = {}
        self.base = base
        self.open()

    def open(self) -> None:
        self.sessions = TestSessions(_ACCOUNTS)
        self.tokens = {uid: self.sessions.issue(uid) for uid in _ACCOUNTS}
        store = SQLiteWorkStore(provision(self.base, self.sessions))
        self.model = _PausedProvider()
        self.brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                store,
                FixtureNotes({}),
                ModelRouter([self.model]),
                project_gateway(_ACCOUNTS, FixtureNotes(self.notes), store),
            )
        )

    async def close(self) -> None:
        await self.brain.shutdown()
        for key in self.tokens.values():
            self.sessions.revoke(key)

    async def cycle(self, index: int, trial: Trial, counts: Counter[str]) -> str:
        owner, peer = _ACCOUNTS if index % 2 == 0 else _ACCOUNTS[::-1]
        counts[owner] += 1
        self.notes[owner] = Note(
            "audit", "fact", trial.note or "No parcel audit.", "Prime/audit.md", "audit"
        )
        self.notes[peer] = Note(
            "audit", "fact", f"Private parcel batch {index}.", "Prime/peer.md", "audit"
        )
        key = self.tokens[owner]
        request = BrainRequest(trial.text, "audit", str(index))
        self.model.admitted.clear()
        async with aclosing(self.brain.stream(key, request)) as events:
            async for event in events:
                if event.kind == EventKind.START:
                    if not self.brain.request_pause(key, event.task_id):
                        return "pause_denied"
                    self.model.admitted.set()
                if event.response:
                    task = event.task_id
                    break
            else:
                return "no_response"
        before = self.brain.inspect(key, task)
        await self.close()
        self.open()
        counts["restarts"] += 1
        with suppress(PermissionError):
            self.brain.inspect(key, task)
            return "stale_access"
        with suppress(LookupError):
            self.brain.inspect(self.tokens[peer], task)
            return "peer_access"
        counts["denials"] += 2
        key = self.tokens[owner]
        if self.brain.inspect(key, task) != before:
            return "changed_snapshot"
        if before.status != Status.CHECKPOINTED or len(before.results) != 1:
            return "missing_checkpoint"

        if tuple(s.call for s in before.dialogue.steps) != trial.calls[:1]:
            return "mis_selected"

        # The peer uses the same project and conversation with a no-tool control.
        peer_key = self.tokens[peer]
        control = await self.brain.handle(
            peer_key, BrainRequest(f"What if {index + 2000} guests attend?", "audit", str(index))
        )
        direct = self.brain.inspect(peer_key, control.task_id)
        if (
            control.status != Status.SUCCEEDED
            or control.text != "What capacity is available?"
            or direct.dialogue.steps
            or direct.results
            or direct.metrics.invalid_calls
        ):
            return "unexpected_control"
        counts["controls"] += 1
        counts["rounds"] += direct.metrics.model_rounds
        reply = await self.brain.resume(key, task)
        job = self.brain.inspect(key, task)
        steps = job.dialogue.steps
        counts["verified"] += len(job.results)
        counts["rounds"] += job.metrics.model_rounds
        if job.metrics.invalid_calls or tuple(s.call for s in steps) != trial.calls:
            return "mis_selected"
        user = self.sessions.authenticate(key)
        timeline = self.brain.deps.store.events(user, task)
        receipts = [(e.fields["step"], e.fields["tool"]) for e in timeline if e.name == "verified"]
        expected = list(enumerate(c.name for c in trial.calls))
        if (
            receipts != expected
            or not all(s.result for s in steps)
            or job.results != [s.result for s in steps]
            or job.results[:1] != before.results
            or sum(e.name == "dispatch" for e in timeline) != len(expected)
        ):
            return "receipt_mismatch"
        if (
            reply.status != Status.SUCCEEDED
            or reply.text != trial.expected
            or reply.sources != (("Prime/audit.md",) if trial.note else ())
            or self.notes[peer].text in repr(job)
        ):
            return "wrong_outcome"
        counts["fulfilled"] += len(expected)
        return ""


async def run(cycles: int = 60, seed: int = 313) -> dict[str, Any]:
    if type(cycles) is not int or not 2 <= cycles <= 1000:
        raise ValueError("Choose 2 to 1000 restart cycles")
    trials = _trials(cycles, seed)
    counts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    timings = []
    cpu = process_time_ns()
    with TemporaryDirectory() as base:
        service = _Service(Path(base))
        try:
            for i, trial in enumerate(trials):
                start = perf_counter_ns()
                try:
                    async with asyncio.timeout(10):
                        issue = await service.cycle(i, trial, counts)
                except TimeoutError:
                    issue = "timeout"
                timings.append((perf_counter_ns() - start) / 1e6)
                if issue:
                    failures[issue] += 1
                    if issue in {"timeout", "peer_access", "stale_access", "pause_denied"}:
                        break
        finally:
            await service.close()
    peak = None
    if sys.platform in ("linux", "darwin"):
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
            2**20 if sys.platform == "darwin" else 1024
        )
    return {
        "provider": "offline simulation",
        "seed": seed,
        "cycles": cycles,
        "attempted": len(timings),
        "dataset_digest": sha256(
            json.dumps([asdict(t) for t in trials], sort_keys=True).encode()
        ).hexdigest(),
        "passed": len(timings) - failures.total(),
        "failures": dict(failures),
        "counts": dict(counts),
        "required": sum(len(t.calls) for t in trials),
        "wall_cycle_ms": round(sum(timings), 3),
        "cpu_ms": round((process_time_ns() - cpu) / 1e6, 3),
        "process_peak_mib": peak,
        "median_cycle_ms": round(median(timings), 3),
        "p95_cycle_ms": round(sorted(timings)[ceil(len(timings) * 0.95) - 1], 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=60)
    parser.add_argument("--seed", type=int, default=313)
    args = parser.parse_args()
    if not 2 <= args.cycles <= 1000:
        parser.error("Choose 2 to 1000 restart cycles")
    report = asyncio.run(run(args.cycles, args.seed))
    print(json.dumps(report, allow_nan=False))
    if report["passed"] != args.cycles:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
