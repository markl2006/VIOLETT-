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
    "phase_1_adapter_full",
]
Status = Literal["running", "cancelling", "succeeded", "failed", "cancelled", "interrupted"]
ADAPTERS = ("phase_1_adapter", "phase_1_adapter_full")
SUITES = ("compatibility", "diagnostic", "qualification", *ADAPTERS)
LANDSCAPE = ("ifeval", "mmlu_pro")
RESEARCH = {"assistant_pilot": "practical", "assistant_matched": "equal_budget"}
PILOTS = (*RESEARCH, "phase_f")
MODELS = ("qwen3.5:9b", "qwen3.5:9b-q4_K_M")
_LOCAL_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?")
CONTEXT = 8192
ADAPTER_CONTEXT = 32768
FAMILIES = ("memory", "planning", "reasoning", "robustness", "tools")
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


def _vocabulary(words: str) -> frozenset[str]:
    return frozenset(words.split())


# Do not serialize exception text, even for validation failures. It can contain
# paths, prompts, model output or arbitrary keys from a response.
_WORKER_MESSAGES = {
    "startup": "The worker could not start the job.",
    "validation": "The worker could not validate the settings or measurements.",
    "execution": "The worker could not complete the benchmark.",
    "result": "The worker could not encode the report.",
    "process": "The worker exited without a complete report.",
}
_WORKER_TYPES = _vocabulary(
    """Exception Fault ModelError AssertionError AttributeError ChildProcessError
    ConnectionError FileNotFoundError ImportError IndexError JSONDecodeError KeyError
    MemoryError ModuleNotFoundError OSError OverflowError PermissionError RuntimeError
    TimeoutError TypeError ValueError ConnectError ConnectTimeout ReadError ReadTimeout"""
)
_WORKER_CODES = _vocabulary(
    """invalid_request invalid_commit invalid_model invalid_digest invalid_candidate_model
    invalid_candidate_digest candidate_digest_mismatch unapproved_candidate invalid_provider
    invalid_adapter_report invalid_trace invalid_runtime invalid_worker_frame time_limit
    invalid_artifact invalid_event invalid_json restricted_artifact storage_limit report_limit
    trace_limit windows_required git_required checkout_changed checkout_unavailable
    model_identity_mismatch residency_not_cleared
    unload_failed unload_timeout environment_changed gpu_changed gpu_unavailable
    expected_one_rtx_5080 invalid_or_unavailable_vram invalid_gpu_utilization invalid_inventory
    invalid_placement missing_or_ambiguous_tag digest_mismatch resident_digest_mismatch
    competing_model_resident unconfirmed_model_residency loaded_context_mismatch cpu_offload
    inconsistent_vram quantization_mismatch unsupported_model unsupported_context invalid_version
    invalid_metadata metadata_unavailable remote_model provider_failed provider_timeout
    provider_disconnected provider_protocol invalid_tool_call incomplete_response context_limit
    output_limit step_limit missing_usage unexpected_thinking"""
)
_WORKER_HINTS = {
    "residency_not_cleared": "Ollama did not confirm an empty inventory after stop.",
    "model_identity_mismatch": "Ollama could not verify both approved model identities.",
    "unexpected_thinking": "Ollama returned thinking output despite the explicit off request.",
    "digest_mismatch": "The installed model does not match the approved digest.",
    "resident_digest_mismatch": "The loaded model does not match the approved digest.",
    "invalid_model": "Model identity did not match the expected settings or trace.",
    "unload_failed": "Ollama did not confirm that all models were unloaded.",
    "competing_model_resident": "Ollama has another model loaded.",
    "time_limit": "The worker exceeded the time limit for this suite.",
}


def worker_error(exc: Exception, reason: str) -> Row:
    """Project an exception onto a closed set of public details for the run journal."""
    kind = type(exc).__name__
    code = vars(exc).get("code") if kind in ("Fault", "ModelError") else None
    return _worker_details(kind, code, reason)


def _worker_details(kind: object, code: object, reason: str) -> Row:
    require(type(reason) is str and reason in _WORKER_MESSAGES, "invalid_worker_frame")
    if type(code) is not str or code not in _WORKER_CODES:
        code = f"worker_{reason}_error"
    return {
        "failure_source": "runtime",
        "exception_type": kind if type(kind) is str and kind in _WORKER_TYPES else "Exception",
        "error": code,
        "reason": reason,
        "message": _WORKER_HINTS.get(code, _WORKER_MESSAGES[reason]),
    }


def validate_worker_error(data: Row) -> None:
    require(
        data == _worker_details(data.get("exception_type"), data.get("error"), data.get("reason")),
        "invalid_worker_frame",
    )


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
                and (
                    key != "thinking"
                    or child is False
                    or (child is True and value.get("context") == ADAPTER_CONTEXT)
                )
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
    candidate_models_by_family: dict[str, dict[str, str]] | None = None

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

        families = self.candidate_models_by_family
        if families is not None:
            require(
                type(families) is dict and set(families) == set(FAMILIES), "model_identity_mismatch"
            )
            tags = set()
            for family in FAMILIES:
                entry = families[family]
                require(
                    type(entry) is dict and entry.keys() == {"tag", "digest"},
                    "model_identity_mismatch",
                )
                name = entry["tag"]
                require(
                    type(name) is str
                    and len(name) <= 128
                    and _LOCAL_TAG.fullmatch(name) is not None
                    and not name.lower().endswith((":local", ":cloud", "-cloud"))
                    and canonical_tag(name) != self.model
                    and canonical_tag(name) not in tags
                    and hex_id(entry["digest"], 64),
                    "model_identity_mismatch",
                )
                if self.candidate_model and canonical_tag(name) == canonical_tag(
                    self.candidate_model
                ):
                    require(entry["digest"] == self.candidate_digest, "model_identity_mismatch")
                tags.add(canonical_tag(name))

    def family_approvals(self) -> list[Row] | None:
        models = self.candidate_models_by_family
        if models is None:
            return None
        return [
            {
                "family": family,
                "tag": canonical_tag(models[family]["tag"]),
                "digest": models[family]["digest"],
            }
            for family in FAMILIES
        ]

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
    family_approvals: list[Row] | None = None

    def to_wire(self) -> Row:
        """Preserve the six-field representation for legacy clients and A/A replay."""
        return {key: value for key, value in asdict(self).items() if value is not None}

    @classmethod
    def parse(cls, obj: Row, config: Config) -> "Settings":
        pair = {"candidate_model", "candidate_digest"}
        optional = pair | {"family_approvals"}
        require(
            type(obj) is dict and obj.keys() - optional == cls.__annotations__.keys() - optional
        )
        settings = cls(**obj)
        require(settings.suite in SUITES + LANDSCAPE + PILOTS and settings.model == config.model)
        context = ADAPTER_CONTEXT if settings.suite in ADAPTERS else CONTEXT
        require(type(settings.context) is int and settings.context == context)
        if "family_approvals" in obj:
            require(
                settings.suite == "phase_1_adapter_full"
                and settings.family_approvals is not None
                and settings.family_approvals == config.family_approvals(),
                "model_identity_mismatch",
            )
        require(type(settings.repeats) is int and 1 <= settings.repeats <= 5)
        require(type(settings.seed) is int and 0 <= settings.seed <= 2**31 - 1)
        if settings.suite == "phase_1_adapter_full":
            require(config.candidate_model is not None, "unapproved_candidate")
            settings = replace(settings, family_approvals=config.family_approvals())
            if not obj.keys() & pair:
                settings = replace(
                    settings,
                    candidate_model=config.candidate_model,
                    candidate_digest=config.candidate_digest,
                )
            require(settings.candidate_model == config.candidate_model, "unapproved_candidate")
        if obj.keys() & pair:
            require(settings.suite in ADAPTERS and type(settings.candidate_model) is str)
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
            or (
                settings.suite == "phase_1_adapter"
                and settings.configuration
                in (
                    "heldout_ext",
                    "train",
                    "train_v2",
                    "train_v3",
                    "train_v4",
                    "train_v5",
                    "train_v6",
                )
            )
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
    adapter_context: NotRequired[int]
    family_approvals: NotRequired[list[Row]]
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
