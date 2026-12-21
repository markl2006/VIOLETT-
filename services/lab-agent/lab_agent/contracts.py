"""Closed request vocabulary and wire records for the Lab v1 protocol."""

import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, NotRequired, TypedDict

Row = dict[str, Any]
Suite = Literal[
    "compatibility",
    "diagnostic",
    "qualification",
    "ifeval",
    "mmlu_pro",
    "assistant_pilot",
    "assistant_matched",
    "phase_f",
    "phase_1_adapter",
]
Status = Literal["running", "cancelling", "succeeded", "failed", "cancelled", "interrupted"]
SUITES = ("compatibility", "diagnostic", "qualification", "phase_1_adapter")
LANDSCAPE = ("ifeval", "mmlu_pro")
RESEARCH = {"assistant_pilot": "practical", "assistant_matched": "equal_budget"}
PILOTS = (*RESEARCH, "phase_f")
MODELS = ("qwen3.5:9b", "qwen3.5:9b-q4_K_M")
_LOCAL_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?")
CONTEXT = 8192
EVENT_LIMIT = 64 * 1024
REPORT_LIMIT = 8 * 1024 * 1024
TRACE_LIMIT = 16 * 1024 * 1024
EVENT_COUNT = 16_000
EVENT_KINDS = {
    "environment_validated",
    "model_identity",
    "task_started",
    "profile_selected",
    "prompt_submitted",
    "generation_started",
    "generation_completed",
    "response",
    "tool_proposed",
    "tool_executed",
    "tool_verified",
    "evaluation",
    "error",
    "resources",
    "task_completed",
    "compatibility_progress",
    "system_sample",
}


class Fault(Exception):
    """Only fixed public error codes may cross the request boundary."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def require(condition: bool, code: str = "invalid_request", status: int = 400) -> None:
    if not condition:
        raise Fault(code, status)


def utc() -> str:
    return datetime.now(UTC).isoformat()


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def decode(raw: bytes) -> Row:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        require(type(value) is dict)
        encode(value).encode("utf-8")  # reject nonfinite numbers and unpaired surrogates
        return value
    except (ValueError, RecursionError):
        raise Fault("invalid_json") from None


def hex_id(text: object, length: int) -> bool:
    return type(text) is str and len(text) == length and bool(re.fullmatch("[0-9a-f]+", text))


def canonical_tag(name: str) -> str:
    """Ollama lists an untagged local name with its default tag."""
    return name if ":" in name else name + ":latest"


_PRIVATE = {
    "reasoning",
    "thinking_content",
    "analysis",
    "chain_of_thought",
    "answer_key",
    "private_key",
    "authorization",
    "token",
    "secret",
    "password",
    "api_key",
    "account",
    "session",
}
_HELD_OUT = {
    "prompt",
    "response",
    "arguments",
    "result",
    "verified_result",
    "review_text",
    "messages",
}
_HIDDEN = re.compile(r"<\s*/?\s*(?:think|analysis)", re.IGNORECASE)


def check_artifact(
    value: Any, restricted: bool, depth: int = 0, *, gate_report: bool = False
) -> None:
    """Reject regressions in producer redaction before storing or streaming a frame."""
    require(depth <= 16, "invalid_artifact")
    if isinstance(value, dict):
        for name, child in value.items():
            key = name.lower()
            # Only the adapter's top-level GateResult is a public score container.
            scores = gate_report and name == "result" and type(child) is dict
            require(
                key not in _PRIVATE
                and (key != "thinking" or child is False)
                and not (restricted and child is not None and key in _HELD_OUT and not scores),
                "restricted_artifact",
            )
            check_artifact(child, restricted, depth + 1)
    elif isinstance(value, list):
        for child in value:
            check_artifact(child, restricted, depth + 1)
    elif isinstance(value, str):
        require(not _HIDDEN.search(value), "restricted_artifact")


@dataclass(frozen=True)
class Config:
    """Persisted only by local configuration, never accepted from a client."""

    commit: str
    digest: str
    model: str = MODELS[0]
    candidate_model: str | None = None
    candidate_digest: str | None = None

    def __post_init__(self) -> None:
        require(hex_id(self.commit, 40), "invalid_commit")
        require(hex_id(self.digest, 64), "invalid_digest")
        require(self.model in MODELS, "invalid_model")
        if self.candidate_model is None:
            require(self.candidate_digest is None, "invalid_candidate_model")
        elif self.candidate_model == self.model:
            require(self.candidate_digest in (None, self.digest), "invalid_candidate_digest")
            # A/A always uses the baseline approval and the original wire record.
            object.__setattr__(self, "candidate_model", None)
            object.__setattr__(self, "candidate_digest", None)
        else:
            name = self.candidate_model
            require(
                type(name) is str
                and len(name) <= 128
                and _LOCAL_TAG.fullmatch(name) is not None
                and not name.lower().endswith((":local", ":cloud", "-cloud")),
                "invalid_candidate_model",
            )
            require(hex_id(self.candidate_digest, 64), "invalid_candidate_digest")

    def to_wire(self) -> Row:
        return {key: value for key, value in asdict(self).items() if value is not None}

    def resolve_candidate(
        self, candidate_model: str | None = None, candidate_digest: str | None = None
    ) -> tuple[str, str]:
        """A client can select a local approval or pin it, never supply an approval."""
        if candidate_model is None or candidate_model == self.model:
            model, digest = self.model, self.digest
        else:
            if candidate_model != self.candidate_model or self.candidate_digest is None:
                raise Fault("unapproved_candidate")
            model, digest = candidate_model, self.candidate_digest
        require(candidate_digest in (None, digest), "candidate_digest_mismatch")
        return model, digest


@dataclass(frozen=True)
class Settings:
    suite: Suite
    model: str
    context: int
    configuration: str
    repeats: int
    seed: int
    candidate_model: str | None = None
    candidate_digest: str | None = None

    def to_wire(self) -> Row:
        """Preserve the six-field representation for legacy clients and A/A replay."""
        return {key: value for key, value in asdict(self).items() if value is not None}

    @classmethod
    def parse(cls, obj: Row, config: Config) -> "Settings":
        optional = {"candidate_model", "candidate_digest"}
        require(
            type(obj) is dict and obj.keys() - optional == cls.__annotations__.keys() - optional
        )
        settings = cls(**obj)
        require(settings.suite in SUITES + LANDSCAPE + PILOTS and settings.model == config.model)
        require(type(settings.context) is int and settings.context == CONTEXT)
        require(type(settings.repeats) is int and 1 <= settings.repeats <= 5)
        require(type(settings.seed) is int and 0 <= settings.seed <= 2**31 - 1)
        if obj.keys() & optional:
            require(settings.suite == "phase_1_adapter" and type(settings.candidate_model) is str)
            require("candidate_digest" not in obj or type(settings.candidate_digest) is str)
            model, digest = config.resolve_candidate(
                settings.candidate_model, settings.candidate_digest
            )
            if model == config.model:
                settings = replace(settings, candidate_model=None, candidate_digest=None)
            else:
                settings = replace(settings, candidate_digest=digest)
        if settings.suite == "phase_f":
            from benchmarks.phase_f.protocol import Profile

            require(settings.seed == 313)
            try:
                Profile.parse(settings.configuration, settings.repeats)
            except ValueError:
                raise Fault("invalid_request") from None
            return settings
        require(
            settings.configuration in ("baseline", "heldout")
            or (settings.suite == "phase_1_adapter" and settings.configuration == "train")
        )
        if settings.suite in RESEARCH:
            require(
                (settings.repeats, settings.seed, settings.configuration) == (2, 313, "baseline")
            )
        elif settings.suite in LANDSCAPE:
            require(
                settings.repeats <= 3
                and settings.seed == 313
                and settings.configuration == "baseline"
            )
        elif settings.suite == "phase_1_adapter":
            require((settings.repeats, settings.seed) == (1, 313))
        elif settings.suite != "qualification":
            require(
                (settings.repeats, settings.seed, settings.configuration) == (1, 313, "baseline")
            )
        return settings


class Run(TypedDict):
    id: str
    status: Status
    settings: Row
    utc: str
    commit: str
    last_seq: int
    error: str | None


class Event(TypedDict):
    seq: int
    utc: str
    kind: str
    data: Row


class Sample(TypedDict):
    gpu: Row | None
    system: Row | None
    ollama: Row | None
    cpu_pct: float | None
    error: str | None


class Health(Sample):
    v: int
    platform: str
    python: str
    commit: str
    model: str
    digest: str
    candidate_model: NotRequired[str]
    candidate_digest: NotRequired[str]
    contexts: list[int]
    suites: list[str]
    latest: Run | None
    landscape: NotRequired[Row]
    research: NotRequired[bool]
    phase_f: NotRequired[bool]


def new_run(name: str, settings: Settings, config: Config) -> Run:
    return Run(
        id=name,
        status="running",
        settings=settings.to_wire(),
        utc=utc(),
        commit=config.commit,
        last_seq=0,
        error=None,
    )
