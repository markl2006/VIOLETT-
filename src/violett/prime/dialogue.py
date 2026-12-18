"""Round state stored with the job. Each proposal owns exactly one observation."""

import json
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from .types import Message, ToolCall


@dataclass
class Metrics:
    model_rounds: int = 0
    tool_rounds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    invalid_calls: int = 0
    reported_rounds: int = 0
    provider_ns: int = 0
    finish_reason: str = ""


@dataclass
class Step:
    call: ToolCall
    round: int
    result: str = ""
    error: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.result or self.error)

    def observation(self) -> Message:
        if not self.complete:
            raise ValueError("Missing tool observation")
        content = json.dumps({"error": self.error}) if self.error else self.result
        return Message("tool", content, tool_name=self.call.name)


@dataclass(frozen=True)
class Block:
    """A retrieval record or an entire historical turn. Evict only as a unit."""

    messages: tuple[Message, ...]
    record: str
    source: str = ""


def _message(value: dict[str, Any]) -> Message:
    return Message(
        value["role"],
        value["content"],
        tuple(ToolCall(**c) for c in value["calls"]),
        value["tool_name"],
        value.get("background", False),
    )


@dataclass
class Dialogue:
    steps: list[Step] = field(default_factory=list)
    background: list[Block] = field(default_factory=list)
    initialized: bool = False
    revision: str = ""
    memory_revision: str = ""

    def has_confirmed_source(self) -> bool:
        """A successful search receipt can still contain no usable source."""
        for block in self.background:
            if (
                block.source
                and not block.source.startswith("procedure:")
                and json.loads(block.record).get("status") == "confirmed"
            ):
                return True
        for step in self.steps:
            if step.result and step.call.name in {"search_notes", "read_note"}:
                observation = json.loads(step.result)
                if any(
                    n.get("status") == "confirmed" for n in observation.get("notes", [observation])
                ):
                    return True
        return False

    def pairs(self) -> tuple[Message, ...]:
        messages = []
        for _, group in groupby(self.steps, key=lambda step: step.round):
            batch = list(group)
            messages.append(Message("assistant", calls=tuple(s.call for s in batch)))
            messages.extend(s.observation() for s in batch)
        return tuple(messages)

    @classmethod
    def decode(cls, data: dict[str, Any]) -> "Dialogue":
        steps = [
            Step(ToolCall(**s["call"]), s["round"], s["result"], s["error"])
            for s in data.get("steps", ())
        ]
        blocks = [
            Block(tuple(_message(m) for m in b["messages"]), b["record"], b["source"])
            for b in data.get("background", ())
        ]
        return cls(
            steps,
            blocks,
            data.get("initialized", False),
            data.get("revision", ""),
            data.get("memory_revision", ""),
        )
