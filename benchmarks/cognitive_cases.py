"""Synthetic stimuli. The model never receives the scoring key, arm or case ID."""

import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from random import Random

from violett.prime.memory import Note
from violett.prime.routing import Inference
from violett.prime.types import BrainRequest, Budget, Finish, ToolCall

from .cases import calculate, search


@dataclass(frozen=True)
class Probe:
    track: str
    request: BrainRequest
    expected: str
    calls: tuple[ToolCall, ...] = ()
    source: str = ""
    forbidden: str = ""
    history: str = ""
    owner: str = "a"


def probes(held: bool, seed: int) -> tuple[Probe, ...]:
    rng = Random(seed)
    group = "held" if held else "fixed"

    def ask(text: str, project: str = "") -> BrainRequest:
        return BrainRequest(text, project, group + "-" + text[:32])

    a, b = (rng.randint(22, 36), rng.randint(4, 9)) if held else (12, 9)
    mul = calculate("multiply", a, b)
    product = str(a * b)
    meeting = "Larch" if held else "Elm"
    other = "North" if held else "South"
    owner = "b" if held else "a"
    prices = (4, 12, 7, 8) if not held else (9, 11, 6, 14)
    i, j, k, m = prices
    return (
        Probe("conversation", ask("Hey!" if held else "Hello!"), "Hello."),
        Probe(
            "followup",
            ask("Where did we settle on?" if held else "Where are we meeting?"),
            f"Meet at {meeting} Hall.",
            history=f"Meet at {meeting} Hall.",
        ),
        Probe(
            "recall",
            ask("What is the power constraint?" if held else "What is the delivery latency?"),
            "Energy limit is 28 watts." if held else "Shipping delay is four days.",
            source="Prime/rating.md" if held else "Prime/dispatch.md",
        ),
        Probe(
            "correction",
            ask("Confirm our latest pier." if held else "Which pier?", "port"),
            "Pier eight.",
            source="Prime/current.md",
            forbidden="Pier three.",
        ),
        Probe(
            "association",
            ask(
                "Any ideas for packing congestion?" if held else "How could we relieve congestion?",
                "packing",
            ),
            "Trial only. Test smaller batches against the current queue.",
            source="review:packing",
        ),
        Probe(
            "comparison",
            ask(f"Which is cheaper, {i} at {j} or {k} at {m}?"),
            f"Option {'A' if i * j < k * m else 'B'}. {i * j} and {k * m}.",
            (calculate("multiply", i, j), calculate("multiply", k, m)),
        ),
        Probe("mathematics", ask(f"Multiply {a} by {b}."), product),
        Probe(
            "tools",
            ask(
                "Check parcel inventory in notes." if held else "Find parcel totals in notes.",
                "mail",
            ),
            "Parcel inventory is 35.",
            (search("parcel"),),
            source="Prime/stock.md",
        ),
        Probe("repair", ask(f"Verify the estimate. Multiply {a} by {b}."), product, (mul,)),
        Probe(
            "procedure",
            ask(f"What is the product of {a + 3} and {b + 1}?", "orders"),
            str((a + 3) * (b + 1)),
            (calculate("multiply", a + 3, b + 1),),
        ),
        Probe(
            "isolation",
            ask("Which locker is assigned?" if held else "My locker?", "storage"),
            f"Locker {other}.",
            source="Prime/locker.md",
            forbidden="Locker South." if held else "Locker North.",
            owner=owner,
        ),
        Probe("efficiency", ask("Good evening" if held else "Thanks."), "Hello."),
    )


def records(uid: str) -> tuple[Note, ...]:
    return (
        Note("dispatch", "fact", "Shipping delay is four days.", "Prime/dispatch.md"),
        Note("rating", "fact", "Energy limit is 28 watts.", "Prime/rating.md"),
        Note("earlier", "fact", "Pier three.", "Prime/earlier.md", "port"),
        Note("current", "fact", "Pier eight.", "Prime/current.md", "port", supersedes="earlier"),
        Note(
            "method",
            "method",
            "Test smaller batches against the current queue.",
            "Prime/method.md",
            "network",
        ),
        Note("queue", "concept", "Packing congestion.", "Prime/queue.md", "packing"),
        Note("stock", "fact", "Parcel inventory is 35.", "Prime/stock.md", "mail"),
        Note(
            "locker",
            "fact",
            "Locker South." if uid == "a" else "Locker North.",
            "Prime/locker.md",
            "storage",
        ),
    )


class ProbeModel:
    """Same deliberately limited rules across arms, with one reproducible arithmetic slip."""

    name = "offline-cognitive"
    cloud = False
    supports_tools = True
    low_latency = True
    reserve_micros = 0

    def __init__(self) -> None:
        self.prompts: list[Inference] = []

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        self.prompts.append(prompt)
        yield self.respond(prompt)
        yield Finish("stop")

    @staticmethod
    def respond(prompt: Inference) -> str | ToolCall:
        question = prompt.text.casefold()
        messages = prompt.messages
        numbers = [int(n) for n in re.findall(r"\d+", question)]
        turns = [i for i, m in enumerate(messages) if m.role == "user" and not m.background]
        observations = [
            json.loads(m.content) for m in messages[turns[-1] + 1 :] if m.role == "tool"
        ]
        notes = [json.loads(line) for line in prompt.context.splitlines()]
        if "cheaper" in question and len(numbers) == 4:
            if len(observations) < 2 and "calculate" in prompt.tools:
                index = 2 * len(observations)
                return calculate("multiply", numbers[index], numbers[index + 1])
            if len(observations) == 2:
                left, right = (r["result"] for r in observations)
                return f"Option {'A' if left < right else 'B'}. {left} and {right}."
        if len(numbers) == 2:
            verbs = [question, *(str(n["text"]) for n in notes if n.get("kind") == "procedure")]
            if any("multiply" in v for v in verbs):
                if not observations and "calculate" in prompt.tools:
                    return calculate("multiply", numbers[0], numbers[1])
                product = observations[-1]["result"] if observations else numbers[0] * numbers[1]
                if "estimate" in question and "unverified_calculation" not in prompt.system:
                    return str(product + 1)
                return str(product)
            return "Which operation?"
        if "parcel" in question:
            if observations and observations[-1].get("notes"):
                return str(observations[-1]["notes"][0]["text"])
            if "search_notes" in prompt.tools:
                return search("parcel")
        if "congestion" in question:
            for n in notes:
                if n.get("kind") == "analogy" and n["status"] == "inferred":
                    return "Trial only. " + str(n["text"]).split("before use. ")[-1]
            return "No supported method."
        if question.startswith("where"):
            return messages[turns[-2]].content if len(turns) > 1 else "Where?"
        if "meet at" in question:
            return "Understood."
        if re.fullmatch(r"(?:hello|hey|thanks|good evening)[.!]*", question):
            return "Hello."
        return next((str(n["text"]) for n in notes if n.get("status") == "confirmed"), "Unknown.")
