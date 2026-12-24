"""Collect verified training rows from local Ollama samples, prioritizing mixed outcomes."""

import argparse
import asyncio
import json
import random
from hashlib import sha256
from pathlib import Path

import httpx

from violett.prime.routing import ModelError

from . import evaluate as adapter
from . import generators

ROOT = Path(__file__).resolve().parents[2] / "runtime"
DEFAULT_MODEL = "qwen3.5:9b"


def task_seed(seed: int, round_number: int, family: str) -> int:
    """Keep generation in a different seed space from the numbered fixture sets."""
    key = f"phase1/self-train/{seed}/{round_number}/{family}".encode()
    return (1 << 64) + int.from_bytes(sha256(key).digest()[:8], "big")


async def sample(client, model, task, seed):
    """Collect training data locally. The benchmark provider deliberately hides thinking."""
    body = {
        "model": model,
        "messages": [{"role": "user", "content": task}],
        "stream": False,
        "think": True,
        "tools": [],
        "truncate": False,
        "shift": False,
        "options": {
            "num_ctx": adapter.CONTEXT,
            "num_predict": adapter._BUDGET.output_tokens,
            # Greedy top_k=1 would make the varied seeds ineffective.
            "temperature": 0.7,
            "seed": seed,
            "top_p": 1,
            "top_k": 40,
        },
    }
    try:
        async with asyncio.timeout(adapter._BUDGET.seconds):
            response = await client.post("/api/chat", json=body)
            response.raise_for_status()
            reply = response.json()
    except (httpx.HTTPError, TimeoutError, ValueError):
        raise ModelError("provider_failed") from None
    if not isinstance(reply, dict) or reply.get("error"):
        raise ModelError("provider_protocol")
    if reply.get("model") != model or reply.get("remote_host") or reply.get("remote_model"):
        raise ModelError("invalid_model")
    if reply.get("done") is not True or reply.get("done_reason") != "stop":
        raise ModelError("incomplete_response")
    message = reply.get("message")
    if not isinstance(message, dict) or message.get("tool_calls"):
        raise ModelError("invalid_response")
    answer, thinking = message.get("content"), message.get("thinking")
    if not isinstance(answer, str) or not isinstance(thinking, str) or not thinking.strip():
        raise ModelError("missing_trace")
    return answer, thinking


async def select(client, model, candidates, *, k, limit, seed):
    """Keep one verified trace per selected task so easy tasks do not get extra weight."""
    mixed, consistent = [], []
    errors = successes = 0
    seeds = iter(random.Random(seed).sample(range(2**31), len(candidates) * k))
    for row in candidates:
        correct = []
        for _ in range(k):
            sample_seed = next(seeds)
            try:
                answer, thinking = await sample(client, model, row["task"], sample_seed)
            except ModelError:
                errors += 1
                continue
            if adapter.score(answer, row["expected"]) == 1.0:
                correct.append(
                    {"answer": answer.strip(), "thinking": thinking, "sample_seed": sample_seed}
                )
        if correct:
            successes += len(correct)
            group = mixed if len(correct) < k else consistent
            group.append(
                {
                    "family": row["family"],
                    "task": row["task"],
                    "expected": row["expected"],
                    "correct_samples": len(correct),
                    **correct[0],
                }
            )
    selected = (mixed + consistent)[:limit]
    stats = {
        "tasks": len(candidates),
        "samples": len(candidates) * k,
        "correct_samples": successes,
        "model_errors": errors,
        "mixed_tasks": len(mixed),
        "all_correct_tasks": len(consistent),
        "no_correct_tasks": len(candidates) - len(mixed) - len(consistent),
        "selected": len(selected),
        "selected_mixed": min(len(mixed), limit),
    }
    return selected, stats


async def collect(
    client,
    *,
    family="all",
    rounds=2,
    samples_per_task=2,
    tasks_per_family=30,
    start_model=DEFAULT_MODEL,
    seed=42,
    output_root=ROOT,
    round_models=(),
):
    """Collect disjoint pools. Each optional later-round model is an already installed tag."""
    if min(rounds, samples_per_task, tasks_per_family) < 1 or len(round_models) >= rounds:
        raise ValueError("Expected positive counts and at most one new model per later round")
    families = generators.FAMILIES if family == "all" else (family,)
    if not set(families) <= set(generators.FAMILIES):
        raise ValueError("Unknown family")
    models = [start_model, *round_models]
    for tag in models:
        adapter.benchmark_provider(tag)  # same local model tag restrictions as evaluation
    output_root = output_root.resolve()
    if any(
        path.parent == generators.ROOT and path.name.startswith("fixtures")
        for path in (output_root, *output_root.parents)
    ):
        raise ValueError("Choose an output root outside fixture directories")
    seen = generators.existing_tasks()
    summaries = []
    for number in range(1, rounds + 1):
        model = models[min(number - 1, len(models) - 1)]
        for name in families:
            folder = output_root / f"adapter-out-self-{number}-{name}"
            if folder.exists():
                raise FileExistsError(f"{folder} already exists. Choose a fresh --out-root.")
            pool_seed = task_seed(seed, number, name)
            # Oversample so active selection has alternatives even with many failures.
            candidates = []
            for row in generators.generate(name, 2 * tasks_per_family, pool_seed):
                if row["task"] not in seen:
                    candidates.append(row)
                    seen.add(row["task"])
            traces, stats = await select(
                client,
                model,
                candidates,
                k=samples_per_task,
                limit=tasks_per_family,
                seed=pool_seed,
            )
            for index, trace in enumerate(traces, 1):
                trace["id"] = f"self-{number}-{name}-{index}"
            rows = [
                {key: trace[key] for key in ("id", "family", "task", "expected")}
                for trace in traces
            ]
            summary = {
                "round": number,
                "family": name,
                "model": model,
                "seed": seed,
                "task_seed": pool_seed,
                "generator_sha256": generators.generator_sha256(),
                "samples_per_task": samples_per_task,
                **stats,
            }
            folder.mkdir(mode=0o700, parents=True)
            (folder / "rows.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
            (folder / "thinking-traces.json").write_text(
                json.dumps({**summary, "traces": traces}, indent=2) + "\n", encoding="utf-8"
            )
            print(json.dumps(summary), flush=True)
            summaries.append(summary)
    return summaries


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=("all", *generators.FAMILIES), default="all")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--samples-per-task", type=int, default=2)
    parser.add_argument("--tasks-per-family", type=int, default=30)
    parser.add_argument("--start-model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--round-model",
        dest="round_models",
        action="append",
        default=[],
        help="Installed tag for the next round, starting with round 2. Repeat as needed.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-root", dest="output_root", type=Path, default=ROOT)
    args = parser.parse_args()
    async with httpx.AsyncClient(
        base_url=adapter.benchmark_provider(args.start_model).url,
        trust_env=False,
        follow_redirects=False,
        timeout=adapter._BUDGET.seconds,
    ) as client:
        await collect(client, **vars(args))


if __name__ == "__main__":
    asyncio.run(main())
