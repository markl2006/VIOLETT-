"""Synthetic, temporary PRIME qualification turns. Never attach real accounts or tools."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.demo import QUESTION, FixtureNotes
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError, ModelRouter
from violett.prime.types import BrainRequest, Budget, EventKind, Finish, Mode, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

from .local_models import Meter, _score

_ACCOUNTS = ("lab", "peer")
_READY = BrainRequest("Reply with only the word READY.", "warmup", mode=Mode.INSTANT)
_HALL = Note("room", "fact", "Our workshop room is Juniper Hall.", "Prime/room.md", "workshop")


@dataclass
class _Background(Meter):
    """Signal receipt of real streamed text, without collecting any of the text."""

    ready: asyncio.Event = field(default_factory=asyncio.Event)
    interrupted: bool = False

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        try:
            async with aclosing(super().stream(prompt, budget)) as parts:
                async for part in parts:
                    if isinstance(part, str) and part:
                        self.ready.set()
                    yield part
        except asyncio.CancelledError:
            self.interrupted = True
            raise


async def _turn(
    deps: BrainDependencies,
    key: str,
    provider: OllamaProvider,
    request: BrainRequest,
    expected: str,
) -> dict[str, Any]:
    meter = Meter(provider)
    brain = PrimeBrain(replace(deps, router=ModelRouter((meter,))))
    try:
        reply = None
        meter.started = perf_counter_ns()
        async with aclosing(brain.stream(key, request)) as events:
            async for event in events:
                if event.kind == EventKind.DELTA and event.text and meter.visible is None:
                    meter.visible = perf_counter_ns() - meter.started
                if event.response is not None:
                    reply = event.response
        report = meter.report()
        if not reply or reply.status != Status.SUCCEEDED:
            raise ModelError(reply.error if reply and reply.error else "turn_failed")
        job = brain.inspect(key, reply.task_id)
        if job.provider != provider.name or not job.cognition or job.cognition.mode != request.mode:
            raise ModelError("wrong_provider_or_profile")
        if meter.first is None or meter.visible is None or not meter.rounds:
            raise ModelError("no_visible_answer")
        # The host asks for citations. Permit one exact source suffix backed by this turn.
        answer = reply.text.strip().removesuffix(".").rstrip()
        for source in reply.sources:
            if answer.endswith((f"[{source}]", f"({source})")):
                answer = answer[: -len(source) - 2].strip().removesuffix(".")
                break
        if answer.casefold() != expected.casefold():
            raise ModelError("unexpected_answer")
        if request.mode == Mode.DEEP:
            score = _score("multistep", reply, job)
            if not score["correct"] or score["tool_errors"] or len(meter.rounds) < 3:
                raise ModelError("unverified_tool_workflow")
            report["verified_calls"] = score["verified_calls"]
        elif job.dialogue.steps:
            raise ModelError("unexpected_call")
        if expected == "Juniper Hall" and _HALL.source not in reply.sources:
            raise ModelError("missing_memory_source")
        return {**report, "mode": request.mode}
    finally:
        await brain.shutdown()


async def _cancel(deps: BrainDependencies, key: str, provider: OllamaProvider) -> dict[str, Any]:
    observer = _Background(provider)
    research = PrimeBrain(replace(deps, router=ModelRouter((observer,)), research=True))
    text = "List the numbers one through three hundred in words, one per line."
    request = BrainRequest(text, "pressure", mode=Mode.THOUGHTFUL)
    background = asyncio.create_task(research.handle(key, request))
    background.add_done_callback(lambda _: observer.ready.set())
    try:
        await observer.ready.wait()
        if background.done() or observer.first is None:
            raise ModelError("no_stream_overlap")
        foreground = await _turn(
            deps, key, provider, replace(_READY, conversation="contended"), "READY"
        )
        reply = await background
        job = research.inspect(key, reply.task_id)
        if (
            not observer.interrupted
            or observer.rounds
            or job.status != Status.CANCELLED
            or job.results
            or job.dialogue.steps
            or job.approval_id
            or job.reply != "Cancelled."
            or deps.inference.research_busy
            or deps.inference.foreground_busy
        ):
            raise ModelError("cancellation_unconfirmed")
        return {
            "cancelled": True,
            "background_first_token_ns": observer.first,
            "foreground": foreground,
        }
    finally:
        background.cancel()
        await asyncio.gather(background, return_exceptions=True)
        await research.shutdown()


async def exercise(
    provider: OllamaProvider,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Keep one throwaway host store across exchanges to exercise history and cancellation."""
    sessions = TestSessions(_ACCOUNTS)
    key = sessions.issue("lab")
    with TemporaryDirectory() as base:
        roots = provision(Path(base), sessions)
        store = SQLiteWorkStore(roots)
        memory = KnowledgeMemory(roots)
        owner = sessions.authenticate(key)
        await memory.propose(owner, _HALL)
        await memory.approve(owner, _HALL.id)
        record = Note(
            "line",
            "fact",
            "Throughput. Earlier 80 units/hour. Current 100 units/hour.",
            "Prime/Projects/multistep.md",
            "line",
        )
        deps = BrainDependencies(
            sessions,
            store,
            memory,
            ModelRouter((provider,)),
            project_gateway(_ACCOUNTS, FixtureNotes({"lab": record}), store),
            budget=Budget(context_tokens=provider.context - 2048, output_tokens=2048, seconds=180),
        )
        try:
            for label, request, answer in (
                ("instant", _READY, "READY"),
                ("warm", replace(_READY, conversation="warm"), "READY"),
                (
                    "memory",
                    BrainRequest(
                        "My badge code is MARBLE. What is our workshop room? Reply with the room name only.",
                        "workshop",
                        mode=Mode.THOUGHTFUL,
                    ),
                    "Juniper Hall",
                ),
                (
                    "follow_up",
                    BrainRequest(
                        "What badge code did I give you in my last message? Reply with the code only.",
                        "workshop",
                        mode=Mode.THOUGHTFUL,
                    ),
                    "MARBLE",
                ),
                (
                    "tools",
                    BrainRequest(
                        QUESTION
                        + " Reply only with the percentage followed by increase or decrease.",
                        "line",
                        mode=Mode.DEEP,
                    ),
                    "25% increase",
                ),
            ):
                yield label, await _turn(deps, key, provider, request, answer)
            label = "cancellation"
            yield label, await _cancel(deps, key, provider)
        except ModelError as exc:
            raise ModelError(f"{label}_{exc.code}") from None
        finally:
            sessions.revoke(key)
