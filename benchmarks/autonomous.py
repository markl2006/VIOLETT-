"""Run or independently replay one synthetic Evolution experiment through PRIME."""

import argparse
import asyncio
import json
import platform
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, time
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.agenda import Goal
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.experiment_families import CANDIDATES, FAMILIES, RETRIEVAL
from violett.prime.experiment_families import family as get_family
from violett.prime.investigations import Exploration
from violett.prime.memory import VaultMemory
from violett.prime.routing import ModelRouter
from violett.prime.work import SQLiteWorkStore

from . import experiments


async def demonstrate(
    seed: int, candidate: str | None = None, *, family: str = RETRIEVAL.name
) -> dict[str, Any]:
    spec = get_family(family)
    if candidate is None:
        candidate = spec.candidates[0]
    if candidate not in spec.candidates:
        raise ValueError("Unknown synthetic comparison")
    with TemporaryDirectory() as tmp:
        sessions = TestSessions(("fixture", "peer"))
        roots = provision(Path(tmp), sessions)
        policy = Exploration(frozenset({"fixture"}), (candidate,))

        def open_host() -> PrimeBrain:
            return PrimeBrain(
                BrainDependencies(
                    sessions,
                    SQLiteWorkStore(roots),
                    VaultMemory(roots),
                    ModelRouter(()),
                    ActionGateway((), {}),
                    exploration=policy,
                )
            )

        start = monotonic()
        first = open_host()
        key = sessions.issue("fixture")
        api = first.investigations
        goal = Goal(
            seed,
            time() + 7200,
            control="" if candidate == spec.candidates[0] else candidate,
            dataset_version=spec.version,
            family=spec.name,
        )
        task = api.propose(key, goal)
        # Only the disposable fixture acts as its owner. No real approval is synthesized.
        api.approve(key, task, api.inspect(key, task).revision)
        await api.run(key, steps=3)
        checkpoint = api.inspect(key, task)
        await first.shutdown()
        sessions.revoke(key)
        key = sessions.issue("fixture")
        second = open_host()
        api = second.investigations
        if api.inspect(key, task) != checkpoint:
            raise RuntimeError("Lost checkpoint")
        await api.run(key)
        item = api.inspect(key, task)
        runtime = second.self_model(key)
        await second.shutdown()
        elapsed = round((monotonic() - start) * 1000, 3)
        if not item.observation or not item.verified or not item.evaluation or not item.stop:
            raise RuntimeError(f"Incomplete bounded investigation ({item.stop})")
        score = item.evaluation
        receipts = [e.data for e in item.trace if "cpu_ms" in e.data]
        return {
            "provider": f"synthetic {spec.name}",
            "config": {
                "family": spec.name,
                "seed": seed,
                "candidate": candidate,
                "version": goal.dataset_version,
                "reopen_after": checkpoint.revision,
            },
            "cases": [asdict(item.observation)],
            "arms": {
                spec.baseline: {"hits": score.baseline},
                "candidate": {"hits": score.assisted},
            },
            "hypothesis": item.hypothesis,
            "evaluation": asdict(score),
            "trace": [asdict(e) for e in item.trace],
            "verified": item.verified,
            "belief": asdict(item.belief),
            "review": item.review,
            "stop": item.stop,
            "cost": {
                "wall_ms": elapsed,
                "worker_cpu_ms": round(sum(r["cpu_ms"] for r in receipts), 3),
                "max_worker_kib": max(r["peak_kib"] for r in receipts),
                "worker_calls": item.used,
                "model_rounds": runtime.model_rounds,
                "context_tokens": 0,
                "external_writes": 0,
                "fixture_approvals": 1,
                "restarts": 1,
                "platform": receipts[0]["platform"],
                "python": platform.python_version(),
            },
        }


def publish(directory: Path, report: dict[str, Any]) -> str:
    return experiments.register(
        directory,
        hypothesis=report["hypothesis"],
        dataset_digest=report["evaluation"]["dataset_digest"],
        seed=report["config"]["seed"],
        report=report,
    )


def _reproducible(report: dict[str, Any]) -> bytes:
    """Omit wall clock values and platform telemetry. Keep actions, budgets and outcomes."""
    volatile = {
        "at",
        "observed",
        "expires",
        "cpu_ms",
        "wall_ms",
        "peak_kib",
        "platform",
        "python",
        "worker_cpu_ms",
        "max_worker_kib",
    }

    def normalized(obj: object) -> object:
        if isinstance(obj, dict):
            return {k: normalized(v) for k, v in obj.items() if k not in volatile}
        if isinstance(obj, (tuple, list)):
            return [normalized(v) for v in obj]
        return obj

    return json.dumps(normalized(report), sort_keys=True, allow_nan=False).encode()


async def replay(directory: Path, run_id: str) -> dict[str, Any]:
    record = experiments.read(directory, run_id)
    report = record["report"]
    name = report["config"].get("family", RETRIEVAL.name)
    if (
        name not in FAMILIES
        or report["provider"] != f"synthetic {name}"
        or record["source_digest"] != experiments._source_digest()
    ):
        raise ValueError("Use the recorded experiment source tree")
    fresh = await demonstrate(record["seed"], report["config"]["candidate"], family=name)
    if record["hypothesis"] != fresh["hypothesis"] or _reproducible(report) != _reproducible(fresh):
        raise ValueError("Independent run does not reproduce the evidence")
    return fresh


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=263)
    parser.add_argument("--family", choices=tuple(FAMILIES), default=RETRIEVAL.name)
    parser.add_argument("--candidate", choices=CANDIDATES)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--verify", metavar="RUN_ID")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.verify and not args.registry:
        parser.error("--verify requires --registry")
    key = args.verify
    if key:
        report = await replay(args.registry, key)
    else:
        if args.candidate and args.candidate not in get_family(args.family).candidates:
            parser.error("The candidate is outside this family")
        report = await demonstrate(args.seed, args.candidate, family=args.family)
        if args.registry:
            key = publish(args.registry, report)
    if args.json:
        print(json.dumps({"run_id": key, **report}, indent=2))
    else:
        score = report["evaluation"]
        print(
            "Synthetic CPU",
            report["config"]["family"],
            "|",
            score["candidate"],
            "|",
            score["baseline"],
            "→",
            score["assisted"],
            "/",
            score["total"],
        )
        print(" → ".join(entry["name"] for entry in report["trace"]))
        print(
            "Reproduced" if args.verify else "Verified",
            report["stop"],
            "|",
            report["review"],
            "| No deployment",
        )
        print(json.dumps(report["cost"]))
        if key:
            print("Run ID", key)


if __name__ == "__main__":
    asyncio.run(main())
