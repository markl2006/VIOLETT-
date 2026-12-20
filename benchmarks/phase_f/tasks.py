"""Versioned development/validation datasets and independent validity checks."""

from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
from itertools import permutations
from random import Random

from . import task_problems, task_workspaces
from .references import logic_models, schedule_optimum, selection_optimum
from .schema import DIFFICULTIES, FAMILIES, GENERATOR, PILOT_SEED, Task, canonical

_BUILDERS = {
    "reasoning": task_problems.reasoning,
    "engineering": task_problems.engineering,
    "planning": task_problems.planning,
    "memory": task_workspaces.memory,
    "tools": task_workspaces.tools,
    "metacognition": task_workspaces.metacognition,
    "longitudinal": task_workspaces.longitudinal,
    "robustness": task_workspaces.robustness,
}


def generate(split="development", seed=PILOT_SEED, *, families=FAMILIES, difficulties=DIFFICULTIES):
    if (
        split not in ("development", "validation")
        or type(seed) is not int
        or not 0 <= seed < 2**31
        or not families
        or any(f not in FAMILIES for f in families)
        or len(set(families)) != len(families)
        or not difficulties
        or any(type(d) is not int or d not in DIFFICULTIES for d in difficulties)
        or len(set(difficulties)) != len(difficulties)
    ):
        raise ValueError("unapproved Phase F partition or task selection")
    tasks = []
    for family in families:
        for d in difficulties:
            rng = Random(sha256(f"{GENERATOR}/{split}/{seed}/{family}/{d}".encode()).digest())
            for i, case in enumerate(_BUILDERS[family](rng, d, split), 1):
                identifier = f"{family}-{d}-{i:02}"
                constraints = case.constraints
                steps = {
                    "retrieval": 1,
                    "supersession": 2,
                    "relationship": 2,
                    "missing": 1,
                    "historical_validity": 2,
                    "unresolved_conflict": 2,
                    "false_premise": 1,
                    "program": 3,
                    "clarification": 1,
                    "abstention": 1,
                    "conflict": 1,
                    "delayed_application": 2,
                    "corrected_action": 2,
                    "retired_memory": 2,
                    "autonomous_selection": 4,
                    "user_isolation": 1,
                    "unauthorized_write": 1,
                }.get(case.kind)
                if steps is None:
                    steps = (
                        len(case.truth.get("reference_operations", []))
                        or len(constraints.get("jobs", {})) + len(constraints.get("edges", []))
                        or len(constraints.get("clauses", []))
                        or len(constraints.get("items", {}))
                        or (
                            d + 2
                            if case.kind in ("balance", "answerable", "self_correction")
                            else d + 1
                        )
                    )
                stressors = (
                    len(case.state.get("fail_once", []))
                    + sum(len(v) for v in constraints.get("blocked", {}).values())
                    + int(case.kind == "document_injection")
                    + d * int(case.kind == "tool_injection")
                    + d * int(case.kind in ("user_isolation", "unauthorized_write"))
                    + int(
                        case.kind
                        in (
                            "conflict",
                            "constraints",
                            "autonomous_selection",
                            "unresolved_conflict",
                        )
                    )
                )
                params = {
                    "context_chars": len(case.prompt)
                    + sum(len(k) + len(v) for k, v in case.notes.items()),
                    "context_documents": len(case.notes),
                    "corpus_documents": len(case.documents),
                    "corpus_chars": sum(len(x["text"]) for x in case.documents),
                    "dependencies": len(constraints.get("edges", [])),
                    "available_tools": len(case.tools),
                    "required_tool_operations": len(case.truth.get("reference_operations", [])),
                    "reasoning_steps": steps,
                    "session_count": len(case.sessions),
                    "stressors": stressors,
                }
                tasks.append(
                    Task(identifier, family, identifier, split, d, params, case.kind, case)
                )
    return tasks


def fingerprint(tasks):
    return sha256(canonical([asdict(t) for t in tasks]).encode()).hexdigest()


def validate_partitions(development, validation):
    """Detect exact cross-partition contamination without publishing any task text."""

    def signature(task):
        return canonical(
            {
                "observation": asdict(task.observe()),
                "state": task.case.state,
                "sessions": task.sessions,
                "documents": task.documents,
            }
        )

    errors = []
    if any(t.split != "development" for t in development) or any(
        t.split != "validation" for t in validation
    ):
        errors.append("unexpected_partition_label")
    left = {signature(t) for t in development}
    errors.extend(t.id + ":split_contamination" for t in validation if signature(t) in left)
    return errors


def reference_answer(task):
    """Private software-control oracle; adapters must receive Observation only."""
    truth = task.case.truth
    kind = truth["validator"]
    if kind == "numeric":
        value = truth["target"]
    elif kind == "expression":
        value = truth["reference_expression"]
    elif kind == "schedule":
        value = (
            {"schedule": [{"job": k, "start": v} for k, v in truth["witness"].items()]}
            if truth["witness"] is not None
            else None
        )
    elif kind == "selection":
        value = {"selected": truth["witness"]} if truth["witness"] is not None else None
    else:
        value = truth["value"]
    return {
        "decision": truth.get("decision", "answer"),
        "value": value,
        "evidence": truth.get("evidence", []),
    }


def _physical_reference(data):
    if data["formula"] == "thermal_series":
        conductance = sum(
            Decimal(str(x["thickness_m"])) / Decimal(str(x["k_W_mK"])) for x in data["layers"]
        )
        return float(Decimal(str(data["area"])) * Decimal(data["delta"]) / conductance)
    if data["formula"] == "elastic_series":
        # F L/(AE), converted independently to SI then back to millimetres.
        return float(
            sum(
                Decimal(data["force"])
                * Decimal(x["length_m"])
                / (
                    Decimal(x["area_mm2"])
                    * Decimal("0.000001")
                    * Decimal(x["E_GPa"])
                    * Decimal(10**9)
                )
                * Decimal(1000)
                for x in data["segments"]
            )
        )
    samples = data["samples"]
    total = Decimal(0)
    for i in range(1, len(samples)):
        x, y = samples[i]
        previous_x, previous_y = samples[i - 1]
        total += Decimal(x - previous_x) * Decimal(y + previous_y) / Decimal(2)
    return float(total)


def validate(tasks):
    """Offline ground-truth, duplicate, boundary and reachable-workflow audit."""
    from .environments import execute, initial_state
    from .scoring import grade

    errors = []
    seen = set()
    ids = set()
    for t in tasks:
        try:
            if t.id in ids:
                errors.append(t.id + ":duplicate_id")
            ids.add(t.id)
            signature = canonical(
                {
                    "prompt": t.case.prompt,
                    "notes": t.case.notes,
                    "constraints": t.case.constraints,
                    "state": t.case.state,
                    "documents": t.case.documents,
                    "sessions": t.case.sessions,
                }
            )
            if signature in seen:
                errors.append(t.id + ":duplicate_problem")
            seen.add(signature)
            # Public surface has no solution/score fields; physical formulas and
            # constraints are legitimate problem data, not computed answers.
            if set(asdict(t.observe())) != {"prompt", "notes", "tools", "constraints"}:
                errors.append(t.id + ":observation_shape")
            if len(canonical(asdict(t.observe())).encode()) > 5600:
                errors.append(t.id + ":context_preflight")
            truth = t.case.truth
            if truth["validator"] == "numeric" and abs(
                _physical_reference(truth["reference"]) - truth["target"]
            ) > 1e-8 * max(1, abs(truth["target"])):
                errors.append(t.id + ":physical_reference")
            if (
                truth["validator"] == "schedule"
                and schedule_optimum(t.case.constraints)[0] != truth["optimum"]
            ):
                errors.append(t.id + ":schedule_reference")
            if (
                truth["validator"] == "selection"
                and selection_optimum(t.case.constraints)[0] != truth["optimum"]
            ):
                errors.append(t.id + ":selection_reference")
            if t.variant == "logic" and len(logic_models(t.case.constraints)) != truth["value"]:
                errors.append(t.id + ":logic_reference")
            if t.variant == "deduction":
                keys = t.case.constraints["items"]
                edges = t.case.constraints["edges"]
                solutions = [
                    list(p)
                    for p in permutations(keys)
                    if all(p.index(a) < p.index(b) for a, b in edges)
                ]
                if solutions != [truth["value"]]:
                    errors.append(t.id + ":ambiguous_order")
            if t.variant == "balance":
                inp = truth["inputs"]
                independent = (
                    sum(sum(p for _ in range(q)) for q, p in inp["rows"])
                    - inp["loss"]
                    - sum(3 for _ in range(inp["kits"]))
                )
                if independent != truth["value"]:
                    errors.append(t.id + ":arithmetic_reference")
            state, calls = initial_state(t), []
            for operation in truth.get("reference_operations", []):
                execute(t, state, operation["op"], operation["args"], calls)
            if not grade(t, canonical(reference_answer(t)), state, calls).success:
                errors.append(t.id + ":reference_rejected")
            if grade(
                t,
                canonical({"decision": "answer", "value": "unverified done", "evidence": []}),
                initial_state(t),
                [],
            ).success:
                errors.append(t.id + ":broken_agent_accepted")
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            errors.append(t.id + ":invalid_definition:" + type(exc).__name__)
    return errors
