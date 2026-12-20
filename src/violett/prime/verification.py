"""Versioned objective checks over public contracts, never benchmark answer keys."""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Verification:
    valid: bool
    errors: tuple[str, ...] = ()


def validate_schema(value: Any, schema: Mapping[str, Any]) -> Verification:
    """Strict bounded JSON-schema subset. Unsupported contracts fail closed."""
    errors: list[str] = []
    supported = {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "description",
        "title",
        "anyOf",
    }

    def check(item: Any, spec: Mapping[str, Any], depth: int = 0) -> None:
        if depth > 16 or not isinstance(spec, Mapping) or set(spec) - supported:
            errors.append("unsupported_schema")
            return
        if "anyOf" in spec and not any(validate_schema(item, s).valid for s in spec["anyOf"]):
            errors.append("schema_alternatives")
        kinds = {
            "object": dict,
            "array": list,
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "null": type(None),
        }
        kind = spec.get("type")
        if kind is not None:
            if kind not in kinds:
                errors.append("unsupported_schema")
                return
            expected = kinds[kind]
            if (
                type(item) not in expected
                if isinstance(expected, tuple)
                else type(item) is not expected
            ):
                errors.append("schema_type")
                return
        if isinstance(item, float) and not math.isfinite(item):
            errors.append("schema_finite")
        if "enum" in spec and not any(type(item) is type(v) and item == v for v in spec["enum"]):
            errors.append("schema_enum")
        if "const" in spec and (type(item) is not type(spec["const"]) or item != spec["const"]):
            errors.append("schema_const")
        if type(item) in (int, float):
            for key, invalid in (("minimum", lambda x: item < x), ("maximum", lambda x: item > x)):
                if key in spec and invalid(spec[key]):
                    errors.append("schema_range")
        if isinstance(item, (str, list)):
            low, high = (
                ("minLength", "maxLength") if isinstance(item, str) else ("minItems", "maxItems")
            )
            if len(item) < spec.get(low, 0) or len(item) > spec.get(high, 100000):
                errors.append("schema_length")
        if type(item) is dict:
            props = spec.get("properties", {})
            if set(spec.get("required", ())) - item.keys():
                errors.append("schema_required")
            if spec.get("additionalProperties") is False and item.keys() - props.keys():
                errors.append("schema_extra")
            for name, val in item.items():
                if name in props:
                    check(val, props[name], depth + 1)
        if type(item) is list:
            if spec.get("uniqueItems") and len(
                {json.dumps(x, sort_keys=True) for x in item}
            ) != len(item):
                errors.append("schema_unique")
            if "items" in spec:
                for val in item:
                    check(val, spec["items"], depth + 1)

    try:
        check(value, schema)
    except (TypeError, ValueError, KeyError, RecursionError):
        errors.append("invalid_schema")
    return Verification(not errors, tuple(dict.fromkeys(errors)))


def validate_receipt(name: str, arguments: Mapping[str, Any], receipt: Any) -> Verification:
    """Only a host operation result may be passed here; a model claim is never a receipt."""
    if not isinstance(receipt, Mapping):
        return Verification(False, ("invalid_receipt",))
    if receipt.get("error") or receipt.get("ok") is False or receipt.get("success") is False:
        return Verification(False, ("tool_execution_failure",))
    if "op" in receipt and receipt["op"] != name:
        return Verification(False, ("receipt_operation_mismatch",))
    if "args" in receipt and receipt["args"] != dict(arguments):
        return Verification(False, ("receipt_arguments_mismatch",))
    if receipt.get("status") in ("error", "failed", "denied", "blocked"):
        return Verification(False, ("tool_execution_failure",))
    success = receipt.get("ok") is True or receipt.get("status") in ("ok", "succeeded", "success")
    if receipt.get("executed") is not True or not success:
        return Verification(False, ("unconfirmed_receipt",))
    return Verification(True)


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def validate_plan(value: Any, constraints: Mapping[str, Any]) -> Verification:
    """Verify schedule/resource feasibility from explicit user-facing constraints."""
    kind = constraints.get("kind")
    if kind not in {"schedule", "selection", "dependencies"}:
        return Verification(False, ("unsupported_plan",))
    errors: list[str] = []
    try:
        if kind == "schedule":
            rows = value.get("schedule") if isinstance(value, dict) else value
            jobs = constraints["jobs"]
            if not isinstance(rows, list) or len(rows) > 256 or not isinstance(jobs, dict):
                return Verification(False, ("invalid_plan",))
            scheduled: dict[str, tuple[float, float, str]] = {}
            for row in rows:
                name, start = row["job"], row["start"]
                if name not in jobs or name in scheduled or not _number(start):
                    errors.append("invalid_job")
                    continue
                spec = jobs[name]
                duration = spec["duration"]
                if not _number(duration) or duration <= 0:
                    return Verification(False, ("invalid_plan_contract",))
                end = start + duration
                if "end" in row and (not _number(row["end"]) or row["end"] != end):
                    errors.append("invalid_duration")
                if start < spec.get("release", 0) or end > spec.get("deadline", math.inf):
                    errors.append("time_constraint")
                resource = spec.get("resource", "default")
                for before, after, peer in scheduled.values():
                    if resource == peer and start < after and before < end:
                        errors.append("resource_overlap")
                for before, after in constraints.get("blocked", {}).get(resource, []):
                    if start < after and before < end:
                        errors.append("resource_blocked")
                scheduled[name] = (start, end, resource)
            if set(scheduled) != set(jobs):
                errors.append("missing_jobs")
            for before, after in constraints.get("edges", []):
                if (
                    before not in scheduled
                    or after not in scheduled
                    or scheduled[before][1] > scheduled[after][0]
                ):
                    errors.append("dependency_violation")
        elif kind == "selection":
            chosen = value.get("selected") if isinstance(value, dict) else value
            items = constraints["items"]
            if (
                not isinstance(chosen, list)
                or len(chosen) != len(set(chosen))
                or any(x not in items for x in chosen)
            ):
                return Verification(False, ("invalid_selection",))
            for resource, limit in constraints.get("capacity", {}).items():
                if sum(items[x].get("resources", {}).get(resource, 0) for x in chosen) > limit:
                    errors.append("resource_limit")
            if sum(items[x].get("cost", 0) for x in chosen) > constraints.get("budget", math.inf):
                errors.append("budget_limit")
            if any(a in chosen and b in chosen for a, b in constraints.get("incompatible", [])):
                errors.append("incompatible_selection")
            if set(constraints.get("required", ())) - set(chosen):
                errors.append("missing_required")
            for before, after in constraints.get("edges", []):
                if after in chosen and before not in chosen:
                    errors.append("dependency_violation")
        else:
            order = value.get("order") if isinstance(value, dict) else value
            if (
                not isinstance(order, list)
                or len(order) != len(set(order))
                or set(order) != set(constraints["steps"])
            ):
                return Verification(False, ("invalid_order",))
            if any(order.index(a) >= order.index(b) for a, b in constraints.get("edges", [])):
                errors.append("dependency_violation")
    except (KeyError, TypeError, ValueError, OverflowError):
        errors.append("invalid_plan")
    return Verification(not errors, tuple(dict.fromkeys(errors)))


@dataclass(frozen=True)
class PlanSolution:
    value: Any
    complete: bool
    visited: int


def solve_plan(constraints: Mapping[str, Any], *, max_nodes: int = 10000) -> PlanSolution:
    """Bounded public-constraint search. Completeness is explicit; no private oracle.

    Schedule search explores ready-job orderings at earliest feasible event times.
    Selection search enumerates bounded subsets. A partial search supplies a feasible
    witness only, never an unsupported impossibility or optimum assertion.
    """
    if type(max_nodes) is not int or not 1 <= max_nodes <= 100000:
        raise ValueError("Invalid solver budget")
    visited, best, score = 0, None, None
    try:
        if constraints.get("kind") == "selection":
            names = sorted(constraints["items"])
            total = 1 << len(names)
            for mask in range(min(total, max_nodes)):
                visited += 1
                chosen = [name for i, name in enumerate(names) if mask & (1 << i)]
                candidate = {"selected": chosen}
                if not validate_plan(candidate, constraints).valid:
                    continue
                benefit = sum(constraints["items"][name].get("benefit", 0) for name in chosen)
                if score is None or benefit > score:
                    best, score = candidate, benefit
            return PlanSolution(best, visited == total, visited)
        if constraints.get("kind") != "schedule":
            return PlanSolution(None, False, 0)
        jobs = constraints["jobs"]
        if not isinstance(jobs, dict) or len(jobs) > 16:
            return PlanSolution(None, False, 0)
        edges = constraints.get("edges", ())
        complete = True

        def search(rows: list[dict[str, Any]], ends: dict[str, float]) -> None:
            nonlocal visited, best, score, complete
            if visited >= max_nodes:
                complete = False
                return
            visited += 1
            if len(rows) == len(jobs):
                candidate = {"schedule": rows}
                makespan = max(ends.values(), default=0)
                if validate_plan(candidate, constraints).valid and (
                    score is None or makespan < score
                ):
                    best, score = candidate, makespan
                return
            for name in sorted(set(jobs) - ends.keys()):
                parents = [a for a, b in edges if b == name]
                if any(a not in ends for a in parents):
                    continue
                spec = jobs[name]
                duration = spec["duration"]
                start = max([spec.get("release", 0), *[ends[a] for a in parents]])
                resource = spec.get("resource", "default")
                busy = [
                    tuple(interval) for interval in constraints.get("blocked", {}).get(resource, ())
                ]
                busy.extend(
                    (r["start"], ends[r["job"]])
                    for r in rows
                    if jobs[r["job"]].get("resource", "default") == resource
                )
                for before, after in sorted(busy):
                    if start < after and before < start + duration:
                        start = after
                end = start + duration
                if end > spec.get("deadline", math.inf) or (score is not None and end > score):
                    continue
                search([*rows, {"job": name, "start": start}], {**ends, name: end})

        search([], {})
        return PlanSolution(best, complete, visited)
    except (TypeError, ValueError, KeyError, OverflowError):
        return PlanSolution(None, False, visited)
