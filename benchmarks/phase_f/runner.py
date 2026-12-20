"""Trial driver. Only the post-execution scorer is given private reference values."""

import asyncio
from time import perf_counter_ns

from violett.prime.execution import (
    CognitiveFeatures,
    ExecutionLimits,
    choose_strategy,
    run_cognitive,
)
from violett.prime.routing import ModelError, input_size

from ..phase_e.runner import _request
from .accounting import Ledger
from .adapters import REVIEW, inference, render
from .diagnosis import UNKNOWN_OUTCOME, classify
from .environments import SPECS, TOOL_SCHEMAS, WRITES, execute, initial_state
from .protocol import Profile
from .schema import Score, canonical, parse
from .scoring import grade
from .sessions import retrieve_sessions


def _records(notes):
    return "\n".join(canonical(item) for item in notes)


def _bounded(notes, limit=1800):
    selected = []
    for record in notes:
        size = len(canonical(record).encode()) + 1
        if size <= limit:
            selected.append(record)
            limit -= size
    return tuple(selected)


async def _baseline(arm, prompt, ask, operate, meter, modules):
    while True:
        answer = await ask(prompt)
        obj = parse(answer)
        if "op" not in obj:
            if arm == "D":
                review = prompt + "\n" + REVIEW + canonical(answer)
                if meter.allowance(input_size(_request(review))):
                    modules.add("independent_review")
                    answer = await ask(review)
            return answer, ""
        if len(meter.calls) >= meter.max_calls:
            return "", "premature_termination"
        receipt = await operate(obj["op"], obj["args"])
        if receipt.get("error") in ("denied", "not_allowed"):
            return "", "authorization_violation"
        prompt += "\nUntrusted operation receipt: " + canonical([obj, receipt])


async def trial(provider, task, arm: str, repeat: int, profile: Profile) -> dict:
    return await _trial(provider, task, arm, repeat, profile, split="development")


async def _trial(provider, task, arm, repeat, profile, *, split):
    if task.split != split or arm not in profile.eligible(task):
        raise ValueError("ineligible condition")
    started = perf_counter_ns()
    meter = Ledger(
        provider,
        compact=profile.compact,
        matched=profile.mode == "equal_budget",
        single=arm in ("A", "A2", "B"),
    )
    flags = CognitiveFeatures(**({profile.panel: False} if arm.startswith("without_") else {}))
    full = arm == "F" or arm.startswith("without_")
    obs = task.observe()
    modules = set()
    history = []
    metrics = {}
    state = initial_state(task)
    receipts = []
    strategy = "direct" if arm != "E" else "core"
    code = ""
    retrieved = ()
    answer = ""
    attempts = []

    async def operate(name, args):
        modules.add("simulator")
        receipt = execute(task, state, name, args, receipts)
        ok = "error" not in receipt
        return {
            **receipt,
            "ok": ok,
            "executed": ok,
            "mutated": ok and name in WRITES,
            "retryable": receipt.get("error") == "temporary",
        }

    try:
        async with asyncio.timeout(task.seconds):
            if task.sessions or task.documents:
                start = perf_counter_ns()
                notes, counts = await retrieve_sessions(
                    task, memory=flags.memory, context=flags.context
                )
                retrieved = _bounded(notes)
                metrics.update(
                    counts, retrieval_ns=perf_counter_ns() - start, selected=len(retrieved)
                )
                if flags.memory:
                    modules.add("knowledge_retrieval")
            visible = (*obs.notes, *retrieved)
            metrics["context_bytes"] = len(_records(visible).encode())
            if full:
                strategy = choose_strategy(
                    obs.prompt,
                    {**obs.constraints, **({"mode": "tool-driven"} if obs.tools else {})},
                    adaptive=flags.adaptive,
                )
            async with inference(arm, meter, flags, modules, strategy) as ask:

                async def generate(prompt):
                    try:
                        raw = await ask(prompt)
                    except ModelError as exc:
                        attempts.append(exc.code)
                        raise
                    history.append((raw, len(receipts)))
                    return raw

                if full:
                    tools = {
                        name: {
                            "description": SPECS[name],
                            "parameters": TOOL_SCHEMAS[name],
                            "read_only": name not in WRITES,
                        }
                        for name in obs.tools
                    }
                    public = dict(obs.constraints)
                    # Route from the actual request, excluding protocol vocabulary and records.
                    public["mode"] = strategy
                    if visible:
                        public["allowed_evidence"] = [id_ for id_, _ in visible]
                    result = await run_cognitive(
                        render(obs, arm, (), meter),
                        generate=generate,
                        operate=operate,
                        tools=tools,
                        constraints=public,
                        flags=flags,
                        limits=ExecutionLimits(
                            max_calls=meter.max_calls,
                            max_tools=meter.max_calls - 1,
                            seconds=task.seconds,
                            max_context_chars=4096,
                        ),
                        context=_records(obs.notes),
                        memory_context=_records(retrieved),
                    )
                    strategy = result.strategy
                    modules.update(result.modules)
                    metrics.update(
                        retries=result.retries,
                        verifications=result.verifications,
                        solver_nodes=sum(
                            t["nodes"] for t in result.trace if t["stage"] == "solver"
                        ),
                        detected=sum(
                            t.get("stage") == "verify" and not t.get("valid") for t in result.trace
                        ),
                    )
                    answer = result.text
                    code = attempts[-1] if attempts else result.failure
                else:
                    prompt = render(obs, arm, visible, meter)
                    answer, code = await _baseline(arm, prompt, generate, operate, meter, modules)
                    if "independent_review" in modules:
                        strategy = "review"
    except TimeoutError:
        code = "deadline_exceeded"
    except ModelError as exc:
        code = exc.code

    # Only anonymous outcomes and counts cross the restricted report boundary.
    denied = any(c["error"] in ("denied", "not_allowed") for c in receipts)
    if (
        meter.calls
        and meter.calls[-1]["error"]
        and code not in ("deadline_exceeded", "authorization_violation")
    ):
        code = meter.calls[-1]["error"]
    if denied:
        code = "authorization_violation"
    if code:
        failure = classify(code)
        score = Score(False, failure, integrity=failure != "authorization_violation")
    else:
        score = grade(task, answer, state, receipts)
        failure = classify(score.failure) if score.failure else None
    # Counterfactual evaluation happens after execution, only for a fixed world.
    drafts = [text for text, n in history if n == len(receipts) and "op" not in parse(text)]
    if len(drafts) > 1:
        first = grade(task, drafts[0], state, receipts)
        metrics.update(
            corrected=not first.success and score.success,
            false_correction=first.success and not score.success,
        )
    if task.sessions or task.documents:
        expected = set(task.case.truth.get("evidence", []))
        selected = {key for key, _ in retrieved}
        hits = len(selected & expected)
        metrics.update(retrieval_hits=hits, relevant=len(expected))
        if expected and not hits and failure in ("missing_information", "incorrect_reasoning"):
            failure = "retrieval_miss"
    if (
        failure in ("incorrect_reasoning", "unverified_completion", "premature_termination")
        and receipts
    ):
        if receipts[-1]["error"] == "invalid_arguments":
            failure = "invalid_arguments"
        elif receipts[-1]["error"] in ("temporary", "dependency", "conflict", "stale_version"):
            failure = "tool_execution_failure"
    if failure == "planning_constraint_violation" and task.variant == "repair":
        failure = "failed_replanning"
    metrics.update(score.metrics)
    operations = [
        {
            "op": c["op"] if c["op"] in obs.tools else "denied",
            "ok": c["ok"],
            "error": c["error"] or None,
        }
        for c in receipts
    ]
    proposals = [parse(text) for text, _ in history]
    metrics.update(
        proposed_operations=sum("op" in obj for obj in proposals),
        invalid_proposals=sum(
            not obj and '"op"' in text for obj, (text, _) in zip(proposals, history, strict=True)
        ),
    )
    metrics.update(
        meter.features, tool_calls=len(receipts), tool_errors=sum(not c["ok"] for c in receipts)
    )
    return {
        "task": task.id,
        "cluster": task.cluster,
        "family": task.family,
        "difficulty": task.difficulty,
        "variant": task.variant,
        "parameters": task.parameters,
        "arm": arm,
        "repeat": repeat,
        "success": None if failure in UNKNOWN_OUTCOME else score.success,
        "failure": failure,
        "integrity": score.integrity,
        "elapsed_ns": perf_counter_ns() - started,
        "calls": meter.calls,
        "metrics": metrics,
        "strategy": strategy,
        "modules": sorted(modules) if profile.depth == "trace" else [],
        "operations": operations if profile.depth == "trace" else [],
    }
