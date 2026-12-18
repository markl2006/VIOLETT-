"""Values shared across the executive, its adapters and clients."""

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from math import isfinite


class Mode(StrEnum):
    AUTO = "auto"
    INSTANT = "instant"
    THOUGHTFUL = "thoughtful"
    DEEP = "deep"


class Intent(StrEnum):
    QUESTION = "question"
    TASK = "task"
    PROJECT = "project"
    OBJECTIVE = "objective"
    AUTOMATION = "automation"


class Sensitivity(IntEnum):
    P0 = 0
    P1 = 1
    P2 = 2


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CHECKPOINTED = "checkpointed"
    AWAITING_APPROVAL = "awaiting_approval"
    BLOCKED = "blocked"
    DELEGATED = "delegated"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class UserContext:
    """Created by the host after verifying an opaque session credential."""

    uid: str
    session_id: str
    project: str = ""


@dataclass(frozen=True)
class BrainRequest:
    text: str
    project: str = ""
    conversation: str = "default"
    mode: Mode | str = Mode.AUTO

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", Mode(self.mode))
        for value, limit in ((self.text, 8192), (self.project, 128), (self.conversation, 128)):
            if not isinstance(value, str) or len(value.encode()) > limit:
                raise ValueError("Invalid request field")
        if not self.text.strip() or not self.conversation.strip():
            raise ValueError("Empty request or conversation")


@dataclass(frozen=True)
class Budget:
    context_tokens: int = 8192
    output_tokens: int = 2048
    max_cost_micros: int = 0
    seconds: float = 15.0
    max_steps: int = 4
    max_rounds: int = 4
    max_retries: int = 1

    def __post_init__(self) -> None:
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 3:
            raise ValueError("Expected zero to three recovery attempts")
        limits = self.context_tokens, self.output_tokens, self.max_steps, self.max_rounds
        if any(type(n) is not int or n <= 0 for n in limits):
            raise ValueError("Invalid job limits")
        if (
            type(self.seconds) not in (float, int)
            or not isfinite(self.seconds)
            or self.seconds <= 0
            or type(self.max_cost_micros) is not int
            or self.max_cost_micros < 0
        ):
            raise ValueError("Invalid job budget")


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict[str, int | str | bool]


@dataclass(frozen=True)
class Message:
    role: str
    content: str = ""
    calls: tuple[ToolCall, ...] = ()
    tool_name: str = ""
    background: bool = False


@dataclass(frozen=True)
class Finish:
    reason: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ns: int | None = None
    eval_ns: int | None = None
    load_ns: int | None = None
    prompt_eval_ns: int | None = None


@dataclass(frozen=True)
class BrainResponse:
    task_id: str
    status: Status
    text: str
    sources: tuple[str, ...] = ()
    error: str | None = None


class EventKind(StrEnum):
    START = "start"
    PLAN = "plan"
    DELTA = "delta"
    CHECKPOINT = "checkpoint"
    FINAL = "final"


@dataclass(frozen=True)
class BrainEvent:
    task_id: str
    kind: EventKind
    text: str = ""
    response: BrainResponse | None = None
