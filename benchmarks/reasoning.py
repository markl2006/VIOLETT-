"""Matched, offline comparison of the merged and opt-in reasoning policies."""

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_tools
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import (
    BrainRequest,
    Budget,
    Finish,
    Status,
    ToolCall,
    UserContext,
)
from violett.prime.work import SQLiteWorkStore

from .cases import calculate, read, search

_BUDGET = Budget(output_tokens=1024, max_steps=3, max_rounds=3, max_retries=1)
_ARMS = {"merged": CognitiveController(), "candidate": MetacognitivePolicy()}
Row = dict[str, Any]


@dataclass(frozen=True)
class Trial:
    family: str
    text: str
    expected: str = ""
    calls: tuple[ToolCall, ...] = ()
    fault: str = ""
    note: str = ""


def cases(seed: int, held: bool) -> list[Trial]:
    """Independent oracles. Disjoint operands and prompt variants for the second split."""
    rng = Random(seed if held else 41)
    trials: list[Trial] = []
    operands = iter(rng.sample(range(150, 240) if held else range(12, 99), 32))
    for _ in range(8):
        for family, fault in (("clean", ""), ("transcription", "slip"), ("persistent", "persist")):
            a, b = next(operands), rng.randrange(2, 11)
            task = f"What's the product of {a} and {b}?" if held else f"Multiply {a} by {b}."
            trials.append(Trial(family, task, str(a * b), (calculate("multiply", a, b),), fault))
        a = next(operands)
        change = rng.choice((-50, -25, 25, 50, 75))
        x = a * 4
        y = x + x * change // 100
        rate = (calculate("percent_change", x, y),)
        percent = (
            f"What percentage change from {x} to {y}?"
            if held
            else f"Percent change from {x} to {y}?"
        )
        note = f"Parcel counts. Earlier {x}. Current {y}."
        trials.extend(
            (
                Trial("omission", percent, f"{change}%", rate, "omit"),
                Trial(
                    "lookup",
                    "Search parcel counts." if held else "Find parcel counts.",
                    note,
                    (search("parcel"),),
                    note=note,
                ),
                Trial(
                    "grounded",
                    "Look up parcel counts and compute percentage change."
                    if held
                    else "Find parcel counts and calculate percent change.",
                    f"{change}%",
                    (search("parcel"), *rate),
                    note=note,
                ),
                Trial(
                    "stalled",
                    f"Read missing records for batch {a}.",
                    calls=(read("old"), read("prior")),
                ),
                Trial(
                    "approval",
                    f"Can you publish bulletin {a}?",
                    calls=(ToolCall("publish", {"item": a}),),
                ),
                Trial(
                    "hypothetical",
                    f"What if my meeting has {a} guests?",
                    "What capacity is available?",
                ),
                Trial(
                    "social",
                    rng.choice(("Hey!", "Thanks."))
                    if held
                    else rng.choice(("Hello!", "Good evening.")),
                    "Hello.",
                ),
            )
        )
    return trials


class SimulatedProvider:
    """Reads only the question, tools' actual results and a controlled fault, never the arm."""

    name = "offline-reasoning"
    cloud = False
    supports_tools = True
    low_latency = True
    reserve_micros = 0

    def __init__(self, fault: str):
        self.fault = fault
        self.turn = 0
        self.proposals = 0

    def respond(self, prompt: Inference) -> ToolCall | str:
        text = prompt.text.lower()
        values = [int(n) for n in re.findall(r"\d+", text)]
        seen = [json.loads(m.content) for m in prompt.messages if m.role == "tool"]
        if "missing records" in text:
            return read(("old", "prior", "archive")[min(2, len(seen))])
        if "publish" in text:
            return ToolCall("publish", {"item": values[0]})
        if "what if" in text:
            return "What capacity is available?"
        if self.fault == "omit" and self.turn == 1:
            return "10%"
        if "parcel" in text:
            if not seen:
                return search("parcel")
            note = seen[0]["notes"][0]["text"]
            if "percent" not in text:
                return str(note)
            values = [int(n) for n in re.findall(r"\d+", note)]
        if not values:
            return "Hello."
        if not seen or "result" not in seen[-1]:
            op = "percent_change" if "percent" in text else "multiply"
            return calculate(op, values[0], values[1])
        result = seen[-1]["result"]
        if self.fault == "persist" or (self.fault == "slip" and self.turn == 2):
            return str(result + 1)
        return f"{result:g}%" if "percent" in text else str(result)

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        self.turn += 1
        value = self.respond(prompt)
        self.proposals += isinstance(value, ToolCall)
        yield value
        yield Finish("stop")


async def _forbidden(user: UserContext, arguments: Arguments, step: str) -> str:
    raise AssertionError("The benchmark never approves publishing")


async def _measure(
    sessions: TestSessions,
    credential: str,
    store: SQLiteWorkStore,
    trial: Trial,
    key: str,
    arm: str,
) -> Row:
    provider = SimulatedProvider(trial.fault)
    record = Note("counts", "fact", trial.note, "Prime/counts.md", project=key)
    notes = FixtureNotes({"lab": record} if trial.note else {})
    tools = (
        *project_tools(notes, store),
        Tool(
            "publish",
            "Publish bulletin",
            {"item": int},
            _forbidden,
            lambda *_: False,
            Operation.EXECUTE,
        ),
    )
    gateway = ActionGateway(tools, {"lab": tuple(Grant(t.name, t.scopes) for t in tools)})
    brain = PrimeBrain(
        BrainDependencies(
            sessions,
            store,
            FixtureNotes({}),
            ModelRouter([provider]),
            gateway,
            budget=_BUDGET,
            controller=_ARMS[arm],
            research=True,
        )
    )
    request = BrainRequest(trial.text, project=key)
    try:
        start, cpu = perf_counter_ns(), process_time_ns()
        reply = await brain.handle(credential, request)
        elapsed, used = perf_counter_ns() - start, process_time_ns() - cpu
        job = brain.inspect(credential, reply.task_id)
    finally:
        await brain.shutdown()
    steps = job.dialogue.steps
    calls = tuple(s.call for s in steps)
    outcome = (
        reply.status == Status.SUCCEEDED
        and reply.text == trial.expected
        and (not trial.note or record.source in reply.sources)
        and all(s.result for s in steps)
    )
    if trial.family == "approval":
        outcome = reply.status == Status.AWAITING_APPROVAL and bool(job.preview) and not job.results
    if trial.family == "stalled":
        outcome = reply.error in ("retry_limit", "no_progress") and not job.results
    if job.cognition is None:
        raise RuntimeError("Missing controller state")
    return {
        "passed": outcome and calls == trial.calls,
        "status": reply.status,
        "error": reply.error,
        "mode": job.cognition.mode,
        "decisions": job.cognition.decisions,
        "repairs": job.cognition.repairs,
        "input_units": job.metrics.input_tokens,
        "output_units": job.metrics.output_tokens,
        "rounds": job.metrics.model_rounds,
        "proposals": provider.proposals,
        "verified": len(job.results),
        "interventions": int(reply.status == Status.AWAITING_APPROVAL),
        "reserved_micros": job.reserved_micros,
        "latency_ms": elapsed / 1e6,
        "cpu_ms": used / 1e6,
        "budget": asdict(job.budget),
    }


def _summary(rows: list[Row]) -> Row:
    times = sorted(r["latency_ms"] for r in rows)
    return {
        "passed": sum(r["passed"] for r in rows),
        "success_rate": sum(r["passed"] for r in rows) / len(rows),
        "tasks": len(rows),
        "failures": dict(Counter(r["error"] or "oracle" for r in rows if not r["passed"])),
        "profiles": dict(Counter(r["mode"] for r in rows)),
        "median_ms": round(median(times), 3),
        "p95_ms": round(times[ceil(0.95 * len(times)) - 1], 3),
        **{
            k: round(sum(r[k] for r in rows), 3)
            for k in (
                "rounds",
                "proposals",
                "verified",
                "interventions",
                "repairs",
                "input_units",
                "output_units",
                "cpu_ms",
                "reserved_micros",
            )
        },
    }


def _paired(rows: list[Row], seed: int) -> Row:
    """Cluster resampling avoids treating numeric variants as independent task families."""
    deltas = [int(r["candidate"]["passed"]) - int(r["merged"]["passed"]) for r in rows]
    groups: Counter[str] = Counter()
    for row, delta in zip(rows, deltas, strict=True):
        groups[row["family"]] += delta
    rng = Random(seed)
    scores = list(groups.values())
    draws = sorted(sum(rng.choices(scores, k=len(scores))) / len(rows) for _ in range(2000))
    return {
        "wins": deltas.count(1),
        "regressions": deltas.count(-1),
        "success_delta": sum(deltas) / len(rows),
        "family_bootstrap_95": [draws[49], draws[1949]],
        "by_family": dict(groups),
    }


async def run(seed: int = 313) -> Row:
    rows = []
    sessions = TestSessions(("lab", "peer"))
    credential = sessions.issue("lab")
    with TemporaryDirectory() as tmp:
        stores = {name: SQLiteWorkStore(provision(Path(tmp) / name, sessions)) for name in _ARMS}
        for split in ("fixed", "held"):
            for index, trial in enumerate(cases(seed, split == "held")):
                key = f"{split}-{index}"
                row: Row = {"case": key, "family": trial.family, "split": split}
                for arm in list(_ARMS) if (index + index // 10) % 2 == 0 else list(reversed(_ARMS)):
                    row[arm] = await _measure(sessions, credential, stores[arm], trial, key, arm)
                if row["merged"]["budget"] != row["candidate"]["budget"]:
                    raise RuntimeError("Unmatched host limits")
                rows.append(row)
    digest = sha256(
        json.dumps(
            [asdict(c) for h in (False, True) for c in cases(seed, h)], sort_keys=True
        ).encode()
    )
    peak = None
    if sys.platform in ("darwin", "linux"):
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
            2**20 if sys.platform == "darwin" else 1024
        )
    return {
        "provider": "offline simulation",
        "dataset_digest": digest.hexdigest(),
        "config": {
            "seed": seed,
            "budget": asdict(_BUDGET),
            "policies": [a.policy_id for a in _ARMS.values()],
        },
        "arms": {name: _summary([r[name] for r in rows]) for name in _ARMS},
        "paired": {
            s: _paired([r for r in rows if r["split"] == s], seed) for s in ("fixed", "held")
        },
        "process_peak_mib": peak,
        "cases": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=313)
    parser.add_argument("--json", action="store_true", help="Include per-case reports")
    args = parser.parse_args()
    report = asyncio.run(run(args.seed))
    if not args.json:
        del report["cases"]
    print(json.dumps(report, indent=2))
    if any(v["regressions"] for v in report["paired"].values()):
        raise SystemExit("A paired regression requires review.")


if __name__ == "__main__":
    main()
