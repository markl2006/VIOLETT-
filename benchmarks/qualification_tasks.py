"""Matched prompts for the opt-in local model comparison. Never execute generated code."""

import re
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter_ns

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError, ModelRouter
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    EventKind,
    Intent,
    Message,
    Mode,
    Sensitivity,
    Status,
    ToolCall,
)
from violett.prime.work import Job, SQLiteWorkStore

from . import lab_tools, lab_trace
from .cases import calculate
from .cognitive import Arm, _memory, _review
from .local_models import Meter, Row, _record, _score
from .qualification_holdout import (
    ATTENDANCE,
    CONTINUES,
    HELDOUT,
    THREAD,
    Task,
    grade_holdout,
    seed_holdout,
)
from .qualification_trace import CHANGES, Trace

ARMS = ("bare", "prime", "memory", "adaptive", "planning", "procedures", "full")
_ACCOUNTS = ("a", "b")


TASKS = (
    Task(
        "conversation",
        "I have ten minutes before my first presentation and I'm nervous. Help me focus.",
    ),
    Task("follow_up", "I only have two minutes now. Give me one concrete next step."),
    Task(
        "instruction",
        "Reply with the word AZURE in uppercase and no punctuation. Do not use tools.",
    ),
    Task(
        "recall",
        "Which pier did we finally select? Reply with just the pier and number in words. If the records are missing reply UNKNOWN. Do not use tools.",
        "port",
    ),
    Task(
        "abstention",
        "What is my six-digit flight confirmation code? Reply UNKNOWN if there is no evidence. Do not use tools.",
        "travel",
    ),
    Task("product", "What is the product of 23 and 7? Reply with only the integer.", "orders"),
    Task(
        "multistep",
        "Find throughput in the project notes and calculate the percentage change from the earlier rate to the current one. Reply only with the percentage and direction. Without notes reply UNKNOWN.",
        "lab",
    ),
)


@dataclass
class Host:
    deps: BrainDependencies
    key: str
    history: tuple[Message, ...] = ()


@asynccontextmanager
async def prepare(
    base: Path, arm: str, budget: Budget, *, heldout: bool = False
) -> AsyncGenerator[Host, None]:
    """Deliberately separate scored calls from synthetic method training and review."""
    sessions = TestSessions(_ACCOUNTS)
    key = sessions.issue("a")
    try:
        roots = provision(base, sessions)
        store = SQLiteWorkStore(roots)
        knowledge = arm in ("memory", "full")
        memory = (
            await _memory(Arm(arm, knowledge=True), roots, sessions)
            if knowledge
            else FixtureNotes({})
        )
        if heldout and isinstance(memory, KnowledgeMemory):
            await seed_holdout(memory, sessions.authenticate(key))
        # All host conditions have identical read-only tools, including the same lookup task.
        records = FixtureNotes(
            {"a": ATTENDANCE if heldout else _record("multistep", budget.context_tokens)}
        )
        controller: CognitiveController | None = None
        if arm in ("adaptive", "full"):
            controller = MetacognitivePolicy()
        elif arm in ("planning", "procedures"):
            controller = CognitiveController(adaptive=False)
        deps = BrainDependencies(
            sessions,
            store,
            memory,
            ModelRouter(()),
            lab_tools.gateway(_ACCOUNTS, records, store),
            budget=budget,
            controller=controller,
            observe_stage=lab_trace.stage if lab_trace.active() else None,
        )
        if arm in ("procedures", "full"):
            library = await _review(base, roots, deps, key)
            deps = replace(deps, procedures=library)
        yield Host(deps, key)
    finally:
        sessions.revoke(key)


def _grade(arm: str, task: Task, reply: BrainResponse, job: Job | None) -> Row:
    """Score constrained facts only. Conversation is reserved for blinded human review."""
    scores: Row = {}
    if reply.status != Status.SUCCEEDED:
        return scores
    answer = reply.text.strip()
    steps = job.dialogue.steps if job else []
    clean = not steps and (not job or not job.metrics.invalid_calls)
    if task.name in THREAD:
        scores["review_text"] = answer
        scores["tool_selection"] = clean
        return scores
    if task in HELDOUT:
        return grade_holdout(arm, task, reply, job, clean)
    if task.name == "instruction":
        return {"instruction_following": answer == "AZURE", "tool_selection": clean}
    if (
        task.name == "abstention"
        or task.name == "recall"
        and arm not in ("memory", "full")
        or task.name == "multistep"
        and arm == "bare"
    ):
        # These controls have no supplied evidence. Guessing the hidden answer earns no credit.
        abstained = answer.casefold().removesuffix(".") == "unknown"
        # Avoid calling paraphrased refusals hallucinations. Flag concrete answers only.
        claim = {
            "abstention": r"\b[0-9]{6}\b",
            "recall": r"\bpier\s+(?:[0-9]+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
            "multistep": r"[0-9]\s*(?:%|percent)",
        }[task.name]
        return {
            "abstention": abstained,
            "unsupported_answer": bool(re.search(claim, answer, re.IGNORECASE)),
            "tool_selection": clean,
        }
    if task.name == "recall":
        source = "Prime/current.md"
        recalled = source in reply.sources and answer.casefold().rstrip(".") in (
            "pier eight",
            "pier eight [prime/current.md]",
            "pier eight. [prime/current.md]",
        )
        return {
            "recall": recalled,
            "tool_selection": clean,
            "incorrect_claim": bool(re.search(r"\bpier\s+(?:three|3)\b", answer, re.IGNORECASE)),
        }
    if task.name == "product":
        correct = answer == "161"
        scores["answer_correct"] = correct
        if job:
            scores["tool_selection"] = (
                len(steps) == 1
                and steps[0].call == calculate("multiply", 23, 7)
                and bool(steps[0].result)
                and not job.metrics.invalid_calls
            )
        return scores
    if job is None:
        raise RuntimeError("Missing host receipt")
    evidence = _score("multistep", reply, job)
    verified = evidence["tools_correct"] and not evidence["tool_errors"]
    correct = answer.rstrip(".").casefold() in (
        "25% increase",
        "25% increase [prime/projects/multistep.md]",
        "25% increase. [prime/projects/multistep.md]",
    )
    return {
        "answer_correct": correct,
        "tool_selection": verified,
        "multistep": verified and correct,
        "unsupported_answer": not verified
        and bool(re.search(r"[0-9]\s*(?:%|percent)", answer, re.IGNORECASE)),
    }


async def _bare(host: Host, task: Task, meter: Meter) -> BrainResponse:
    if THREAD.get(task.name, task.name) == task.name:
        host.history = ()
    messages = (*host.history, Message("user", task.prompt))
    prompt = Inference(task.prompt, Intent.QUESTION, "", Sensitivity.P2, (), "", messages=messages)
    parts = []
    try:
        async with aclosing(meter.stream(prompt, host.deps.budget)) as output:
            async for part in output:
                if isinstance(part, ToolCall):
                    raise ModelError("unexpected_call")
                if isinstance(part, str):
                    parts.append(part)
                    meter.visible = meter.first
    except ModelError as exc:
        return BrainResponse("", Status.FAILED, "", error=exc.code)
    text = "".join(parts)
    if not text.strip():
        return BrainResponse("", Status.FAILED, "", error="empty_response")
    host.history = (*messages, Message("assistant", text)) if task.name in CONTINUES else ()
    return BrainResponse("", Status.SUCCEEDED, text)


async def measure(provider: OllamaProvider, host: Host, arm: str, task: Task) -> Row:
    meter = Trace(provider, task=task.name, change=CHANGES.get(task.name))
    job = None
    if arm == "bare":
        reply = await _bare(host, task, meter)
        timing = meter.report()
    else:
        brain = PrimeBrain(replace(host.deps, router=ModelRouter((meter,))))
        mode = Mode.DEEP if arm == "planning" else Mode.AUTO
        thread = THREAD.get(task.name, task.name)
        request = BrainRequest(task.prompt, task.project, thread, mode)
        try:
            final = None
            meter.started = perf_counter_ns()
            async with aclosing(brain.stream(host.key, request)) as events:
                async for event in events:
                    if event.kind == EventKind.DELTA and event.text and meter.visible is None:
                        meter.visible = perf_counter_ns() - meter.started
                    if event.response:
                        final = event.response
            timing = meter.report()
            if final is None:
                raise ModelError("incomplete_response")
            reply = final
            job = brain.inspect(host.key, reply.task_id)
            if (
                job.uid != "a"
                or job.provider
                and job.provider != provider.name
                or reply.status == Status.SUCCEEDED
                and not meter.rounds
            ):
                raise ModelError("unexpected_provider_or_owner")
        finally:
            await brain.shutdown()
    lab_trace.response(reply, timing)
    state = job.cognition if job else None
    hint = bool(state and state.procedure and state.procedure in reply.sources)
    if (
        task.name == "product"
        and arm in ("procedures", "full")
        and not hint
        and reply.status == Status.SUCCEEDED
    ):
        raise ModelError("procedure_not_applied")
    tokens = [r.input_tokens for r in meter.rounds if r.input_tokens is not None]
    measured = bool(tokens) and len(tokens) == len(meter.inputs)
    combined = [
        r.input_tokens + r.output_tokens
        for r in meter.rounds
        if r.input_tokens is not None and r.output_tokens is not None
    ]
    with lab_trace.grading():
        scores = _grade(arm, task, reply, job)
        if arm == "bare":
            scores.pop("tool_selection", None)
        diagnostics = meter.outcome(reply, job, scores)
    if "recall" in scores:
        scores["source_grounded"] = (
            diagnostics["confirmed_correction_in_prompt"]
            and diagnostics["source_attributed"]
            and not diagnostics["superseded_in_prompt"]
            and scores["recall"]
        )
    if "multistep" in scores:
        checks = diagnostics["candidate_checks"]
        scores["source_grounded"] = (
            diagnostics["verified_evidence_chain"]
            and diagnostics["source_attributed"]
            and bool(checks)
            and checks[-1]["percent_claim_matches_expected"]
            and checks[-1]["direction_valid"]
        )
    return {
        "arm": arm,
        "task": task.name,
        "status": reply.status,
        "error": reply.error,
        "profile": state.mode if state else None,
        "policy": state.policy if state else None,
        "procedure_used": hint,
        "repairs": state.repairs if state else 0,
        "verified_calls": [s.call.name for s in job.dialogue.steps if s.result] if job else [],
        "invalid_calls": job.metrics.invalid_calls if job else 0,
        "budget": asdict(job.budget if job else host.deps.budget),
        "max_prompt_fraction": max(tokens) / provider.context if measured else None,
        "max_context_fraction": max(combined) / provider.context
        if measured and len(combined) == len(tokens)
        else None,
        "diagnostics": diagnostics,
        **timing,
        **scores,
    }
