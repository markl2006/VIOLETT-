"""Opt-in, loopback-only comparison with synthetic data and no model management."""

import argparse
import asyncio
import json
import re
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any

import httpx

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway, source_refs
from violett.prime.demo import QUESTION, FixtureNotes
from violett.prime.memory import Note
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError, ModelRouter, input_size
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    EventKind,
    Finish,
    Intent,
    Message,
    Sensitivity,
    Status,
    ToolCall,
)
from violett.prime.work import Job, SQLiteWorkStore

from . import lab_trace
from .cases import calculate

_PROBES = {
    "conversation": "I'm nervous about giving my first demo. What can I do in the next minute?",
    "math": "How many items fit in 17 boxes of 12? Reply with only the number.",
    "programming": (
        "What integer does this Python 3 code print? Reply with only the number.\n"
        "a = [1, 2, 3]\nb = a[::-1]\na[0] = 9\nprint(10*b[-1] + a[0])"
    ),
    "memory": "What is our workshop's agreed location?",
    "context": "Which crew and final route did we choose? Omit any superseded route.",
    "multistep": QUESTION,
}
_SHARED = ("conversation", "math", "programming")
_ACCOUNTS = ("lab-a", "lab-b")
Row = dict[str, Any]


def _record(case: str, window: int) -> Note:
    if case == "context":
        noise = " ".join(f"Log {i} checked." for i in range(window // 12))
        text = "Crew Coral. Route Rook. " + noise[: window - 5500] + " Correction. Route Cedar."
    elif case == "memory":
        text = "The workshop location is Juniper Hall."
    else:
        text = "Throughput. Earlier 80 units/hour. Current 100 units/hour."
    return Note(
        case,
        "fact",
        text,
        f"Prime/Projects/{case}.md",
        project="lab",
        supersedes="draft" if case == "context" else "",
    )


@dataclass
class Meter:
    """Observe only validated adapter chunks, never raw frames or hidden thinking."""

    provider: OllamaProvider
    rounds: list[Finish] = field(default_factory=list)
    inputs: list[int] = field(default_factory=list)
    started: int = field(default_factory=perf_counter_ns)
    first: int | None = None
    visible: int | None = None
    name = "ollama"
    cloud = False
    supports_tools = True
    reject_proposals = False
    low_latency = True
    reserve_micros = 0

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        self.inputs.append(input_size(prompt))
        lab_trace.submitted(prompt, budget, self.inputs[-1], len(self.inputs))
        started = perf_counter_ns()
        async with aclosing(self.provider.stream(prompt, budget)) as stream:
            async for part in stream:
                if self.reject_proposals and isinstance(part, ToolCall):
                    # Closed-book tasks reject the attempt before tracing a proposal.
                    raise ModelError("invalid_tool_call")
                if isinstance(part, (Finish, ToolCall)):
                    lab_trace.generated(part, len(self.inputs), perf_counter_ns() - started)
                if isinstance(part, Finish):
                    self.rounds.append(part)
                elif isinstance(part, str) and part and self.first is None:
                    self.first = perf_counter_ns() - self.started
                yield part

    def report(self) -> Row:
        complete = bool(self.inputs) and len(self.inputs) == len(self.rounds)
        rate = None
        if complete and all(r.output_tokens is not None and r.eval_ns for r in self.rounds):
            tokens = sum(r.output_tokens or 0 for r in self.rounds)
            rate = tokens * 1e9 / sum(r.eval_ns or 0 for r in self.rounds)
        return {
            "elapsed_ns": perf_counter_ns() - self.started,
            "first_token_ns": self.first,
            "first_visible_ns": self.visible,
            "decode_tokens_per_second": rate,
            "input_bounds": self.inputs,
            # The two extra durations travel in Lab events. Keep the CLI
            # report identical to the established qualification contract.
            "rounds": [
                {k: v for k, v in asdict(r).items() if k not in ("load_ns", "prompt_eval_ns")}
                for r in self.rounds
            ],
        }


def verified_change(job: Job, earlier: int, current: int, source: str) -> bool:
    """Require a clean ordered lookup and calculation, with the expected source and operands."""
    steps = job.dialogue.steps
    return (
        len(steps) in (2, 3)
        and not job.metrics.invalid_calls
        and all(step.result and not step.error for step in steps)
        and steps[-1].call == calculate("percent_change", earlier, current)
        and all(a.round < b.round for a, b in pairwise(steps))
        and [step.call.name for step in steps[:-1]]
        in (["search_notes"], ["search_notes", "read_note"])
        and any(source in source_refs(s.call, s.result) for s in steps[:-1])
    )


def _score(case: str, reply: BrainResponse, job: Job | None = None) -> Row:
    ok = reply.status == Status.SUCCEEDED
    text = reply.text.strip() if ok else ""
    result: Row = {"status": reply.status, "error": reply.error, "correct": None}
    if case == "conversation":
        result["review"] = text
    elif case in ("math", "programming"):
        result["correct"] = text == ("204" if case == "math" else "19")
    elif case in ("memory", "context"):
        expected = ("Juniper Hall",) if case == "memory" else ("Coral", "Cedar")
        result["correct"] = (
            f"Prime/Projects/{case}.md" in reply.sources
            and all(re.search(rf"\b{word}\b", text, re.IGNORECASE) for word in expected)
            and not re.search(r"\bRook\b", text, re.IGNORECASE)
        )
    if job is not None:
        result["profile"] = job.cognition.mode if job.cognition else None
        steps = job.dialogue.steps
        result["verified_calls"] = [s.call.name for s in steps if s.result]
        result["tool_errors"] = job.metrics.invalid_calls + sum(bool(s.error) for s in steps)
        if case == "multistep":
            source = "Prime/Projects/multistep.md"
            result["tools_correct"] = source in reply.sources and verified_change(
                job, 80, 100, source
            )
            result["correct"] = result["tools_correct"] and bool(
                re.search(r"\b25(?:\.0+)?\s*(?:%|percent)", text, re.IGNORECASE)
            )
    return result


async def _prime(provider: OllamaProvider, case: str, budget: Budget) -> Row:
    sessions = TestSessions(_ACCOUNTS)
    credential = sessions.issue(_ACCOUNTS[0])
    notes = FixtureNotes({_ACCOUNTS[0]: _record(case, provider.context)})
    with TemporaryDirectory() as directory:
        store = SQLiteWorkStore(provision(Path(directory), sessions))
        meter = Meter(provider)
        brain = PrimeBrain(
            BrainDependencies(
                sessions,
                store,
                notes if case in ("memory", "context") else FixtureNotes({}),
                ModelRouter((meter,)),
                project_gateway(_ACCOUNTS, notes, store),
                budget=budget,
            )
        )
        request = BrainRequest(_PROBES[case], project="lab")
        try:
            reply = None
            meter.started = perf_counter_ns()
            async with aclosing(brain.stream(credential, request)) as events:
                async for event in events:
                    if event.kind == EventKind.DELTA and event.text and meter.visible is None:
                        meter.visible = perf_counter_ns() - meter.started
                    if event.response is not None:
                        reply = event.response
            times = meter.report()
            if reply is None:
                raise RuntimeError("Missing final event")
            job = brain.inspect(credential, reply.task_id)
            return {**times, **_score(case, reply, job), "budget": asdict(job.budget)}
        finally:
            await brain.shutdown()
            sessions.revoke(credential)


async def _bare(provider: OllamaProvider, case: str, budget: Budget) -> Row:
    text = _PROBES[case]
    prompt = Inference(
        text, Intent.QUESTION, "", Sensitivity.P2, (), "", messages=(Message("user", text),)
    )
    parts = []
    meter = Meter(provider)
    try:
        async with aclosing(meter.stream(prompt, budget)) as stream:
            async for item in stream:
                if isinstance(item, ToolCall):
                    raise ModelError("unexpected_call")
                if isinstance(item, str):
                    parts.append(item)
        meter.visible = meter.first
        reply = BrainResponse("", Status.SUCCEEDED, "".join(parts))
    except ModelError as exc:
        reply = BrainResponse("", Status.FAILED, "", error=exc.code)
    return {**meter.report(), **_score(case, reply), "budget": asdict(budget)}


async def _metadata(client: httpx.AsyncClient, path: str, **query: object) -> Row:
    raw = bytearray()
    async with (
        asyncio.timeout(15),
        client.stream(
            "POST" if query else "GET",
            f"/api/{path}",
            json=query or None,
            headers={"Accept-Encoding": "identity"},
        ) as response,
    ):
        if (
            response.status_code != 200
            or response.headers.get("content-encoding", "identity") != "identity"
        ):
            raise ModelError("metadata_unavailable")
        async for chunk in response.aiter_bytes():
            if len(raw) + len(chunk) > 4 * 1024 * 1024:
                raise ModelError("invalid_metadata")
            raw.extend(chunk)
    data = json.loads(raw)
    if not isinstance(data, dict) or "error" in data:
        raise ModelError("invalid_metadata")
    if data.get("remote_model") or data.get("remote_host"):
        raise ModelError("remote_model")
    return data


async def _placement(client: httpx.AsyncClient, digest: str) -> Row:
    processes = (await _metadata(client, "ps"))["models"]
    for model in processes:
        if model["digest"] == digest:
            return {key: model.get(key) for key in ("size", "size_vram", "context_length")}
    return {}


def _fingerprint(value: str | None) -> str | None:
    return sha256(value.encode()).hexdigest() if value else None


async def compare(
    provider: OllamaProvider,
    *,
    live: bool,
    contexts: Sequence[int],
    repeats: int,
    candidate: str = "all",
) -> AsyncGenerator[Row, None]:
    if live is not True or not provider.url.startswith("http:") or provider.token:
        raise ValueError("Use --live with a token-free loopback Ollama")
    if (
        not contexts
        or len(contexts) > 3
        or len(set(contexts)) != len(contexts)
        or any(type(w) is not int or w not in (8192, 16384, 32768) for w in contexts)
        or type(repeats) is not int
        or not 1 <= repeats <= 20
    ):
        raise ValueError("Use 8192, 16384 or 32768 context units and 1 to 20 repeats")
    current = provider.model.removesuffix(":local")
    models = {
        "configured": current if ":" in current else current + ":latest",
        "9b": "qwen3.5:9b-q4_K_M",
        "27b": "qwen3.5:27b-q4_K_M",
    }
    selected = list(dict.fromkeys(models.values())) if candidate == "all" else [models[candidate]]
    async with httpx.AsyncClient(
        base_url=provider.url,
        transport=provider.transport,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        version = (await _metadata(client, "version"))["version"]
        installed = {m["name"]: m for m in (await _metadata(client, "tags"))["models"]}
        for model in selected:
            row: Row = {
                "model": model,
                "configured": model == models["configured"],
                "version": version,
                "transport": "injected" if provider.transport is not None else "loopback",
            }
            if model not in installed:
                yield {**row, "skip": "not_installed"}
                continue
            digest = installed[model]["digest"]
            for window in contexts:
                local = replace(provider, model=model, context=window, allow_thinking=False)
                base = {**row, "digest": digest, "context": window}
                try:
                    info = await _metadata(
                        client, "show", model=model + ":local", options={"num_ctx": window}
                    )
                except ModelError as exc:
                    yield {**base, "skip": exc.code}
                    continue
                details = info["details"]
                if (
                    model in (models["9b"], models["27b"])
                    and details["quantization_level"] != "Q4_K_M"
                ):
                    yield {**base, "skip": "quantization_mismatch"}
                    continue
                base.update(
                    {
                        "quantization": details["quantization_level"],
                        "parameters": details["parameter_size"],
                        "template_sha256": _fingerprint(info.get("template")),
                        "parameters_sha256": _fingerprint(info.get("parameters")),
                        "thinking": False,
                    }
                )
                budget = Budget(context_tokens=window - 2048, output_tokens=2048, seconds=180)
                schedule = [("prime", "conversation", 0)] + [
                    (lane, case, repeat)
                    for repeat in range(1, repeats + 1)
                    for case in _PROBES
                    for lane in (("bare", "prime") if case in _SHARED else ("prime",))
                ]
                for lane, case, repeat in schedule:
                    before = await _placement(client, digest)
                    start = datetime.now(UTC).isoformat()
                    run = _prime if lane == "prime" else _bare
                    result = await run(local, case, budget)
                    after = await _placement(client, digest)
                    residency = "cold"
                    if before:
                        residency = (
                            "warm" if before["context_length"] == window else "other_context"
                        )
                    yield {
                        **base,
                        "utc": start,
                        "case": case,
                        "lane": lane,
                        "repeat": repeat,
                        "residency": residency,
                        "before": before,
                        "after": after,
                        **result,
                    }
                    if not repeat and result["status"] != Status.SUCCEEDED:
                        break


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--contexts", nargs="+", type=int)
    parser.add_argument("--candidate", choices=("all", "configured", "9b", "27b"), default="all")
    args = parser.parse_args(argv)

    async def run() -> None:
        provider = OllamaProvider.from_env()
        async for row in compare(
            provider,
            live=args.live,
            repeats=args.repeats,
            contexts=args.contexts or [provider.context],
            candidate=args.candidate,
        ):
            print(json.dumps(row, allow_nan=False), flush=True)

    try:
        asyncio.run(run())
    except (ValueError, KeyError, TypeError, TimeoutError, ModelError, httpx.HTTPError):
        parser.error("Check the loopback environment, benchmark limits and local Ollama metadata")


if __name__ == "__main__":
    main()
