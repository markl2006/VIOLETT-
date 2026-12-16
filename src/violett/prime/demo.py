"""A synthetic project task, run offline or against an explicitly selected local model."""

import argparse
import asyncio
import json
import re
from collections.abc import AsyncGenerator, Iterator, Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .access import TestSessions, provision
from .brain import BrainDependencies, PrimeBrain
from .builtins import project_gateway
from .memory import Note
from .routing import Inference, ModelRouter, Provider
from .types import BrainRequest, Budget, EventKind, Finish, Status, ToolCall, UserContext
from .work import SQLiteWorkStore

QUESTION = (
    "Find the throughput figures in my project notes. Calculate the percentage change "
    "from the earlier value to the current one and explain what it means."
)


class FixtureNotes:
    """Explicit fixture records keep the live check independent of real vaults and the OS."""

    def __init__(self, records: Mapping[str, Note]):
        self._records = records

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        note = self._records.get(user.uid)
        return (note,) if note and note.project == request.project else ()


class SimulatedAnalyst:
    """Deterministic test policy. The arithmetic operands come from tool observations."""

    name = "simulated-analyst"
    cloud = False
    low_latency = True
    reserve_micros = 0
    supports_tools = True

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        for part in self._respond(prompt):
            yield part
        yield Finish("stop")

    @staticmethod
    def _respond(prompt: Inference) -> Iterator[str | ToolCall]:
        message = prompt.messages[-1]
        if message.role == "user":
            if not re.search(r"%|percent|growth|increase|change", prompt.text, re.IGNORECASE):
                yield "Which change would you like me to calculate?"
                return
            yield ToolCall("search_notes", {"query": "throughput"})
            return
        data = json.loads(message.content)
        if message.tool_name == "search_notes" and data.get("notes"):
            yield ToolCall("read_note", {"note_id": data["notes"][0]["id"]})
        elif message.tool_name == "read_note" and "text" in data:
            values = dict(re.findall(r"(Earlier|Current) (\d+)", data["text"]))
            if "Earlier" in values and "Current" in values:
                yield ToolCall(
                    "calculate",
                    {
                        "operation": "percent_change",
                        "left": int(values["Earlier"]),
                        "right": int(values["Current"]),
                    },
                )
            else:
                yield "Which earlier and current values should I compare?"
        elif message.tool_name == "calculate" and "result" in data:
            direction = "increase" if data["result"] > 0 else "decrease"
            yield f"Throughput went from {data['left']} to {data['right']} units per hour. "
            if data["result"]:
                yield f"That’s a {abs(data['result']):g}% {direction} over the earlier rate."
            else:
                yield "That’s a 0% change."
        else:
            yield "I couldn't find enough evidence to make the comparison."


async def demonstrate(
    provider: Provider, budget: Budget, question: str = QUESTION, *, chat: bool = False
) -> bool:
    accounts = ("example-a", "example-b")
    sessions = TestSessions(accounts)
    with TemporaryDirectory() as base:
        store = SQLiteWorkStore(provision(Path(base), sessions))
        record = Note(
            "line",
            "project",
            "# Throughput\nEarlier 80 units/hour. Current 100 units/hour.",
            "Prime/Projects/line.md#Throughput",
            project="sample",
        )
        # The model must fetch the evidence. It isn't preloaded into the prompt.
        tools = project_gateway(accounts, FixtureNotes({accounts[0]: record}), store)
        brain = PrimeBrain(
            BrainDependencies(
                sessions,
                store,
                FixtureNotes({}),
                ModelRouter((provider,)),
                tools,
                budget=budget,
            )
        )
        credential = sessions.issue(accounts[0])
        if chat:
            print("Synthetic project session. Enter a blank line to exit.")
            try:
                while text := input("> ").strip():
                    reply = await brain.handle(credential, BrainRequest(text, project="sample"))
                    print(reply.text)
                    if reply.sources:
                        print(*reply.sources)
            except EOFError:
                print()
            finally:
                await brain.shutdown()
                sessions.revoke(credential)
            return True
        request = BrainRequest(question, project="sample")
        started = perf_counter()
        first = response = None
        async for event in brain.stream(credential, request):
            if first is None and (event.kind == EventKind.DELTA or event.response is not None):
                first = perf_counter() - started
            if event.response:
                response = event.response
        elapsed = perf_counter() - started
        if response is None or first is None:
            raise RuntimeError("Stream ended without a response")
        job = brain.inspect(credential, response.task_id)
        await brain.shutdown()
        sessions.revoke(credential)
        verified = [s for s in job.dialogue.steps if s.result]
        print(
            f"Provider {provider.name} · {job.metrics.model_rounds} model rounds · "
            f"{job.metrics.tool_rounds} tool rounds"
        )
        print(" → ".join(s.call.name for s in verified))
        print(response.text)
        print(response.status, *response.sources)
        metrics = job.metrics
        units = "tokens" if metrics.reported_rounds == metrics.model_rounds else "estimated units"
        print(f"First response {first * 1000:.1f} ms · total {elapsed * 1000:.1f} ms")
        print(
            f"Input {metrics.input_tokens} · output {metrics.output_tokens} {units} · "
            f"{metrics.reported_rounds}/{metrics.model_rounds} rounds reported usage"
        )
        expected = ToolCall("calculate", {"left": 80, "right": 100, "operation": "percent_change"})
        return (
            response.status == Status.SUCCEEDED
            and record.source in response.sources
            and len(verified) >= 2
            and verified[-1].call == expected
            and any(
                s.call.name in {"search_notes", "read_note"} and s.round < verified[-1].round
                for s in verified
            )
            and bool(re.search(r"\b25(?:\.0+)?\s*(?:%|percent)", response.text, re.IGNORECASE))
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a synthetic note-to-calculation workflow")
    parser.add_argument(
        "--live", action="store_true", help="Use a configured local Ollama endpoint"
    )
    parser.add_argument("--ask", default=QUESTION, help="Rephrase the throughput comparison")
    parser.add_argument(
        "--chat", action="store_true", help="Keep a live synthetic session open for follow-ups"
    )
    args = parser.parse_args()
    if args.chat and not args.live:
        parser.error("--chat requires --live and an explicitly configured endpoint")
    provider: Provider = SimulatedAnalyst()
    budget = Budget()
    if args.live:
        from .ollama import OllamaProvider

        try:
            provider = OllamaProvider.from_env()
            budget = Budget(context_tokens=provider.context - 2048, output_tokens=2048, seconds=180)
        except ValueError as exc:
            parser.error(str(exc))
    if not asyncio.run(demonstrate(provider, budget, args.ask, chat=args.chat)):
        raise SystemExit("The demonstration did not verify the full workflow.")


if __name__ == "__main__":
    main()
