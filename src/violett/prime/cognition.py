"""Host-owned cognitive policy. Plans contain observable requirements, never private reasoning."""

import json
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, ClassVar

from .actions import ActionError
from .planning import Plan, Route
from .types import BrainRequest, Budget, Mode

if TYPE_CHECKING:
    from .work import Job


@dataclass(frozen=True)
class Stage:
    key: str
    criterion: str
    requires: tuple[str, ...] = ()


@dataclass
class CognitiveState:
    mode: Mode
    selection: str
    stages: tuple[Stage, ...]
    completed: tuple[str, ...] = ()
    uncertainties: list[str] = field(default_factory=list)
    candidates: int = 0
    repairs: int = 0
    procedure: str = ""
    version: int = 1
    policy: str = "merged-v1"
    decisions: list[str] = field(default_factory=list)

    @classmethod
    def decode(cls, data: dict[str, Any]) -> "CognitiveState":
        if data["version"] != 1:
            raise ValueError("Unsupported cognitive state")
        stages = tuple(
            Stage(s["key"], s["criterion"], tuple(s["requires"])) for s in data["stages"]
        )
        values = data.copy()
        values.update(mode=Mode(data["mode"]), stages=stages, completed=tuple(data["completed"]))
        return cls(**values)

    def note(self, issue: str) -> None:
        if issue not in self.uncertainties:
            self.uncertainties.append(issue)

    def include_board(self, job: "Job", recent: tuple["Job", ...]) -> bool:
        """Keep scoped work and explicit actions. For unscoped chat, look for tracking intent."""
        if job.request.project or job.plan.route is not Route.ANSWER:
            return True
        if job.dialogue.initialized:
            # Never change the menu because another turn completed during a pause.
            return "skip_project_state" not in self.decisions
        text = job.request.text
        if _WORK_STATUS.search(text):
            return True
        if recent and _FOLLOW_UP.search(text):
            last = recent[0]
            if last.dialogue.revision == job.dialogue.revision and (
                _WORK_STATUS.search(last.request.text)
                or any(s.call.name == "project_state" and s.result for s in last.dialogue.steps)
            ):
                return True
        self.decisions.append("skip_project_state")
        return False

    def progress(self, job: "Job") -> None:
        """Derive progress only from durable observations, including after a restart."""
        verified = {step.call.name for step in job.dialogue.steps if step.result}
        done: list[str] = []
        for step in job.dialogue.steps:
            if step.error:
                self.note(step.error)
        for stage in self.stages:
            if not set(stage.requires).issubset(done):
                continue
            if (
                stage.key == "sources"
                and job.dialogue.has_confirmed_source()
                or stage.key == "calculate"
                and "calculate" in verified
                or stage.key in ("option_a", "option_b")
                and _observed_cost(job, stage.key)
                or stage.key == "answer"
                and job.status.value == "succeeded"
            ):
                done.append(stage.key)
        self.completed = tuple(done)
        if self.decisions and job.status.value == "succeeded":
            self.decisions.append("stop_accepted")

    def instruction(self, *, confirmed_source: bool = False) -> str:
        if self.mode is Mode.INSTANT:
            return "Answer briefly. No tools. Ask if essential information is missing."
        if self.mode is Mode.THOUGHTFUL:
            return "Check relevant sources and assumptions. Use only necessary tools."
        # A supplied record can satisfy a lookup, but its relevance still needs checking.
        # Keep this hint bounded by the original criterion used when packing the prompt.
        pending = [
            "Check the supplied evidence."
            if s.key == "sources" and confirmed_source
            else s.criterion
            for s in self.stages
            if s.key not in self.completed
        ]
        guidance = "Check each dependency. " + " ".join(pending)
        if self.repairs:
            guidance += f" Last check failed ({self.uncertainties[-1]}). Correct it using evidence."
        return guidance


_SIMPLE = re.compile(
    r"(?:hi|hello|hey|good (?:morning|evening)|thanks?(?: you)?|thank you|ok(?:ay)?|bye)[!. ?]*$",
    re.IGNORECASE,
)
_EVIDENCE = re.compile(
    r"\b(?:notes?|ledger|records?|sources?|files?|project|find|look up|retrieve|search)\b",
    re.IGNORECASE,
)
_WORK_STATUS = re.compile(
    r"\b(?:project_state|(?:project|task|job) (?:ids?|board|list|queue|state|going)|"
    r"(?:list|show|check|which|what|any) (?:me )?(?:(?:the|my|our|recent|active) )?"
    r"(?:projects?|tasks?|jobs?)|agenda|backlog|to[ -]?dos?|"
    r"status(?:es)?|progress|pending|blocked|blockers?|waiting on|awaiting|outstanding|"
    r"overdue|unfinished|incomplete|paused|queued|approvals?|checkpoints?|"
    r"(?:still|anything|what(?:['’]s| is)) (?:open|running|left)|what remains|leave off|"
    r"[0-9a-f]{32})\b",
    re.IGNORECASE,
)
_FOLLOW_UP = re.compile(
    r"\b(?:again|others?|more|those|these|they|them|it|that|what about|how about)\b",
    re.IGNORECASE,
)
_MATH = re.compile(
    r"\b(?:calculat\w*|percent(?:age)?|multiply|divide|arithmetic|total)\b|%", re.IGNORECASE
)
_COMPLEX = re.compile(
    r"\b(?:step by step|trade-?offs?|counterfactual|what if|diagnose|verify|audit|debug|contradict\w*|dependencies|compare alternatives)\b",
    re.IGNORECASE,
)
# A deliberately narrow, executable counterfactual contract. Prices are whole units.
_PRICES = re.compile(
    r"\bwhich (?:is|would be) cheaper[,:? ]+"
    r"(\d{1,8}) (?:at|x) \$?(\d{1,8}) (?:or|versus|vs\.?) "
    r"(\d{1,8}) (?:at|x) \$?(\d{1,8})[?.! ]*$",
    re.IGNORECASE,
)


def _prices(request: BrainRequest) -> tuple[tuple[int, int], ...]:
    match = _PRICES.search(request.text.strip())
    if not match:
        return ()
    a, b, c, d = map(int, match.groups())
    return ((a, b), (c, d))


_PRODUCT = re.compile(
    r"\b(?:multiply|product of)\s+(-?\d{1,18})\s+(?:by|and)\s+(-?\d{1,18})(?!\w|[.,]\d)",
    re.IGNORECASE,
)
_PRODUCT_LEAD = re.compile(
    r"(?:please\s+)?(?:(?:what(?:['’]s| is)|compute|calculate|find|give me|tell me|can you|"
    r"could you)\s+)?(?:the\s+)?",
    re.IGNORECASE,
)
_PRODUCT_END = re.compile(
    r"[\s.!?,]*(?:(?:reply|answer|respond|return|output|give|show)"
    r"(?:\s+(?:me|with|as|only|just|the|an?|result|number|integer|digits?|value|product|answer))+"
    r"[.!?]?)?",
    re.IGNORECASE,
)


def _product_request(request: BrainRequest, *, direct: bool = False) -> tuple[int, int] | None:
    match = _PRODUCT.search(request.text)
    if not match or len(re.findall(r"\d+", request.text)) != 2:
        return None
    if direct and (
        not _PRODUCT_LEAD.fullmatch(request.text[: match.start()].lstrip())
        or not _PRODUCT_END.fullmatch(request.text[match.end() :].rstrip())
    ):
        return None
    return int(match[1]), int(match[2])


def _direct_product(job: "Job") -> tuple[int, int] | None:
    """Narrow the menu only for a direct question with two literal operands."""
    if job.plan.route is not Route.ANSWER:
        return None
    return _product_request(job.request, direct=True)


def product_tools(job: "Job", tools: tuple[str, ...]) -> tuple[str, ...]:
    if "add" in tools and _direct_product(job):
        return tuple(name for name in tools if name != "add")
    return tools


def product_guidance(job: "Job", tools: tuple[str, ...]) -> str:
    product = _direct_product(job)
    if not product or "calculate" not in tools:
        return ""
    if _observed_product(job, *product):
        return "Use the verified product in the requested format."
    return (
        "Call calculate with operation multiply, left and right in the user's order. "
        "Wait for the verified result before answering."
    )


def _observed_product(job: "Job", a: int, b: int) -> bool:
    return any(
        s.result
        and s.call.name == "calculate"
        and s.call.arguments.get("operation") == "multiply"
        and (s.call.arguments.get("left"), s.call.arguments.get("right")) in ((a, b), (b, a))
        and json.loads(s.result)["result"] == a * b
        for s in job.dialogue.steps
    )


def verify_product(job: "Job", answer: str, tools: tuple[str, ...] = ()) -> None:
    # The cognitive controller already requires receipts for a wider range of requests.
    product = _product_request(job.request) if job.cognition or not tools else _direct_product(job)
    if not product:
        return
    if (
        not job.cognition
        and "calculate" not in tools
        and not re.search(r"\d", answer)
        and (answer.strip().casefold().rstrip(".") == "unknown" or answer.rstrip().endswith("?"))
    ):
        return
    a, b = product
    if not _observed_product(job, a, b):
        raise ActionError("missing_calculation")
    if not re.search(rf"(?<![.\d-]){a * b}(?!\d|\.\d)", answer):
        raise ActionError("unverified_calculation")


def _observed_cost(job: "Job", key: str) -> bool:
    choices = _prices(job.request)
    if not choices:
        return False
    a, b = choices[int(key == "option_b")]
    return _observed_product(job, a, b)


def _verify_prices(job: "Job", answer: str) -> None:
    choices = _prices(job.request)
    if not choices:
        return
    if not all(_observed_cost(job, key) for key in ("option_a", "option_b")):
        raise ActionError("missing_comparison")
    left, right = (a * b for a, b in choices)
    verdict = "equal" if left == right else ("A" if left < right else "B")
    labels = re.findall(r"\b(?:option [ab]|equal)\b", answer, re.IGNORECASE)
    expected = "equal" if verdict == "equal" else f"option {verdict.lower()}"
    numbers = [int(v) for v in re.findall(r"(?<![-.\d])\d+(?!\d|\.\d)", answer)]
    if not labels or labels[0].lower() != expected or numbers != [left, right]:
        raise ActionError("wrong_comparison")


@dataclass(frozen=True)
class CognitiveController:
    """Choose a profile once. Overrides can change strategy but never expand a host limit."""

    adaptive: bool = True
    policy_id: ClassVar[str] = "merged-v1"

    def before_round(self, job: "Job", tools: tuple[str, ...]) -> None:
        """Optional policy checkpoint before each generation, including resumed turns."""

    def select(self, request: BrainRequest, route: Plan) -> CognitiveState:
        text = request.text.strip()
        evidence = bool(_EVIDENCE.search(text))
        math = bool(_MATH.search(text) or _PRODUCT.search(text))
        prices = _prices(request)
        mode = Mode(request.mode)
        reason = "override"
        if mode is Mode.AUTO:
            if not self.adaptive:
                mode, reason = Mode.THOUGHTFUL, "fixed_profile"
            elif _SIMPLE.fullmatch(text):
                mode, reason = Mode.INSTANT, "short_social_turn"
            elif prices or (evidence and math) or _COMPLEX.search(text) or len(text) > 900:
                mode, reason = Mode.DEEP, "multiple_checks"
            else:
                mode, reason = Mode.THOUGHTFUL, "selective_context"
        stages: list[Stage] = []
        if route.route is Route.ANSWER:
            if prices:
                for key, (a, b) in zip(("option_a", "option_b"), prices, strict=True):
                    stages.append(Stage(key, f"Verify {a} × {b} using calculate multiply."))
                criterion = "Give the cheaper option first (Option A, Option B or Equal), then only the two totals in original order."
            else:
                if evidence:
                    stages.append(Stage("sources", "Find relevant sourced evidence."))
                if math:
                    stages.append(
                        Stage(
                            "calculate",
                            "Use calculate with the observed values.",
                            tuple(s.key for s in stages),
                        )
                    )
                criterion = "Verify the conclusion or identify what is missing."
        else:
            criterion = route.criteria
        stages.append(Stage("answer", criterion, tuple(s.key for s in stages)))
        return CognitiveState(mode, reason, tuple(stages))

    def limit(self, state: CognitiveState, plan: Plan, budget: Budget) -> Budget:
        if state.mode is Mode.INSTANT and plan.route is Route.ANSWER:
            return replace(budget, output_tokens=min(384, budget.output_tokens), max_retries=0)
        return budget

    @staticmethod
    def can_retry(job: "Job", code: str, tools: tuple[str, ...]) -> bool:
        """A hard contract requiring a new receipt cannot be repaired in prose."""
        required = code == "missing_comparison" or (
            code == "missing_calculation" and _product_request(job.request) is not None
        )
        return not required or (
            "calculate" in tools
            and len(job.dialogue.steps) < job.budget.max_steps
            and job.metrics.tool_rounds < job.budget.max_rounds
        )

    @staticmethod
    def verify(job: "Job", answer: str) -> None:
        _verify_prices(job, answer)
        verify_product(job, answer)

    @staticmethod
    def repair(job: "Job", code: str) -> bool:
        state = job.cognition
        if not state:
            return False
        state.note(code)
        if (
            state.mode is not Mode.DEEP
            or state.repairs + sum(bool(s.error) for s in job.dialogue.steps)
            >= job.budget.max_retries
            or code
            not in {
                "missing_calculation",
                "unverified_calculation",
                "missing_comparison",
                "wrong_comparison",
            }
            or job.metrics.output_tokens >= job.budget.output_tokens
            or any(
                step.call.name not in {"read_note", "search_notes", "calculate", "add"}
                for step in job.dialogue.steps
            )
        ):
            return False
        state.repairs += 1
        return True
