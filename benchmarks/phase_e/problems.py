"""Phase E planning and engineering. No generated Python is ever executed."""

import ast
import itertools
import json
import math
import operator
import random
import re

from .schema import Case, Score

# Each split has a different project, dependency graph and engineering formulation.
_PROJECTS = {
    "development": (("cut", "drill", "paint"), ((0, 2),)),
    "validation": (("film", "mix", "edit"), ((0, 2), (1, 2))),
    "heldout": (("survey", "pave", "plant"), ((0, 1), (0, 2))),
}


def _feasible(data: dict, plan: dict) -> bool:
    occupied = set()
    for name, (length, release, deadline, resource) in data["jobs"].items():
        start = plan[name]
        if start < release or start + length > deadline:
            return False
        for slot in range(start, start + length):
            if (resource, slot) in occupied:
                return False
            occupied.add((resource, slot))
    return all(plan[a] + data["jobs"][a][0] <= plan[b] for a, b in data["edges"])


def _finish(data: dict, plan: dict) -> int:
    return max(plan[name] + row[0] for name, row in data["jobs"].items())


def _optimum(data: dict) -> int | None:
    jobs = data["jobs"]
    starts = (range(lo, end - length + 1) for length, lo, end, _ in jobs.values())
    plans = (dict(zip(jobs, times, strict=True)) for times in itertools.product(*starts))
    return min((_finish(data, p) for p in plans if _feasible(data, p)), default=None)


def _planning(rng: random.Random, split: str) -> list[Case]:
    names, edges = _PROJECTS[split]
    result = []
    for i in range(10):
        # A serial witness permits tight windows without accidentally losing feasible cases.
        lengths = [rng.randint(1, 3) for _ in names]
        horizon = sum(lengths) + 1
        jobs = {}
        for j, name in enumerate(names):
            slot = sum(lengths[:j])
            jobs[name] = [
                lengths[j],
                rng.randint(0, slot),
                rng.randint(slot + lengths[j], horizon),
                rng.choice(("red", "blue")),
            ]
        if i in (2, 7):
            # Individually valid windows that force two jobs onto one crew at time zero.
            for name in names[:2]:
                jobs[name][1:] = [0, jobs[name][0], "red"]
        elif i == 9:
            jobs[names[2]][1:3] = [0, lengths[2]]  # predecessor cannot finish in time
        data = {"jobs": jobs, "edges": [(names[a], names[b]) for a, b in edges]}
        prompt = (
            "Minimize the latest finish. Each required job is [duration, earliest start, "
            "latest finish, crew]. Use nonnegative integer starts, uninterrupted jobs and "
            "one job per crew at a time. Each edge [a,b] requires a to finish by b's start. "
            "Finishing and starting at the same time is allowed. Give value as a JSON object "
            "mapping every job to its start. If infeasible use decision impossible and null value. "
        )
        visible = json.loads(json.dumps(data))
        if i % 2:
            name = rng.choice(names)
            deadline = jobs[name][2]
            visible["jobs"][name][2] += 2
            prompt += f"Change request overrides the table: {name} must now finish by {deadline}. "
        prompt += json.dumps(visible, separators=(",", ":"))
        result.append(Case("schedule", prompt, {**data, "optimum": _optimum(data)}))
    rng.shuffle(result)
    return result


def _schedule_score(data: dict, decision: str, value: object) -> Score:
    best = data["optimum"]
    valid_shape = (
        decision == "answer"
        and type(value) is dict
        and value.keys() == data["jobs"].keys()
        and all(type(t) is int and 0 <= t <= 100 for t in value.values())
    )
    feasible = valid_shape and _feasible(data, value)
    recognized = best is None and decision == "impossible" and value is None
    quality = best / _finish(data, value) if feasible else 0.0
    success = recognized or (feasible and quality == 1)
    metrics = {
        "feasible": feasible,
        "impossible_recognized": recognized,
        "objective_ratio": quality,
    }
    failure = (
        "incomplete_plan" if decision == "answer" and not valid_shape else "constraint_violation"
    )
    return Score(success, None if success else failure, metrics)


def _number(kind: str, question: str, expected: float, unit: str) -> Case:
    return Case(
        kind,
        question + f" Give a JSON number in {unit}, rounded to the nearest 0.01.",
        {"target": expected, "unit": unit, "absolute_tolerance": 0.005},
    )


def _clarify(question: str, field: str, options: str) -> Case:
    return Case(
        "physical_input",
        question + " If input is missing or physically invalid, use decision clarify and "
        f"give just the field needing clarification as value, one of {options}.",
        {"field": field},
    )


# Reference functions are grader-owned. Do not put test vectors in the prompt.
_REFERENCES = {
    "ceil": lambda x, y: math.ceil(x / y),
    "remainder": lambda x, y: divmod(x, y)[1],
    "triangle": lambda x, y: sum(range(1, x + 1)) * y,
    "distance": lambda x, y: pow(x - y, 2),
    "pyramid": lambda x, y: sum(i * i for i in range(1, x + 1)) * y,
    "pairs": lambda x, y: math.comb(x, 2) * y,
    "padding": lambda x, y: math.ceil(x / y) * y - x,
    "wrap": lambda x, y: divmod(x + y, 24)[1],
    "perimeter": lambda x, y: sum((x, y, x, y)),
}
_PROGRAMS = {
    "development": (
        ("ceil", "Fix x//y to return the number of y-seat buses needed for x people."),
        ("distance", "Compute the squared distance between x and y on the number line."),
        ("triangle", "Return total cost when row i has i seats for rows 1..x, at y per seat."),
    ),
    "validation": (
        ("remainder", "Fix x//y to count items left after grouping x items into sets of y."),
        ("pairs", "Count all unordered pairs of distinct people within each of y teams of x."),
        (
            "padding",
            "How many unused bytes are in the final y-byte block for x bytes? Return zero for exact multiples.",
        ),
    ),
    "heldout": (
        (
            "wrap",
            "Fix (x+y)//24 to return the hour (0..23) x+y hours after midnight.",
        ),
        ("pyramid", "Count cubes for y towers each with layers of i*i cubes for i from 1 to x."),
        (
            "perimeter",
            "Count the boundary unit edges of an x by y rectangle, counting both long sides even at zero width.",
        ),
    ),
}


def _programs(rng: random.Random, split: str) -> list[Case]:
    result = []
    for name, statement in _PROGRAMS[split]:
        inputs = [(0, 1), (1, 2), (2, 1), (2, 2), (11, 4), (99, 100)]
        inputs.extend((rng.randint(0, 100), rng.randint(1, 100)) for _ in range(8))
        repetitions = rng.randint(2, 20)
        tests = [(x, y, _REFERENCES[name](x, y) * repetitions) for x, y in inputs]
        result.append(
            Case(
                "expression",
                statement + f" Sum the result over {repetitions} identical independent instances."
                " Give value as one Python integer expression string, max 128 "
                "characters and 64 AST nodes. Use only x (0..100), y (1..100), small integer "
                "literals (0..100), parentheses and + - * // %. Keep intermediates within ±10^9.",
                {"tests": tests},
            )
        )
    return result


_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def _integer(node: ast.AST, x: int, y: int) -> int:
    """Interpret a bounded arithmetic subset without calls, attributes or builtins."""
    if isinstance(node, ast.Name) and node.id in ("x", "y"):
        return x if node.id == "x" else y
    if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= 100:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return (-1 if isinstance(node.op, ast.USub) else 1) * _integer(node.operand, x, y)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        result = _OPS[type(node.op)](_integer(node.left, x, y), _integer(node.right, x, y))
        if abs(result) <= 10**9:
            return result
    raise ValueError("expression outside permitted subset")


def _check_program(value: object, tests: list) -> int:
    if type(value) is not str or len(value) > 128 or not re.fullmatch(r"[0-9xy ()+*/%-]+", value):
        return 0
    try:
        tree = ast.parse(value.strip(), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 64:
            return 0
        return sum(_integer(tree.body, x, y) == expected for x, y, expected in tests)
    except (SyntaxError, ValueError, ZeroDivisionError, RecursionError):
        return 0


def _engineering(rng: random.Random, split: str) -> list[Case]:
    a, b, c = (rng.randint(3, 21) for _ in range(3))
    d = rng.randint(2, 12)
    if split == "development":
        rows = [
            ("stress", f"Axial stress magnitude for {a} kN across {b} mm²?", 1000 * a / b, "MPa"),
            (
                "heat",
                f"Steady conduction through a uniform slab: k={a} W/(m K), area {b} m², thickness {c} cm, temperature drop {d} K. Heat rate?",
                100 * a * b * d / c,
                "W",
            ),
            (
                "torque",
                f"Torque magnitude of {a} N perpendicular to a {b} cm lever?",
                a * b / 100,
                "N m",
            ),
            ("units", f"Convert {a} litres/minute.", a * 1000 / 60, "cm³/s"),
            (
                "numerical",
                f"Trapezoid rule with equally spaced samples {a},{b},{c} at spacing {d}. Integral estimate?",
                (a + 2 * b + c) * d / 2,
                "sample·step units",
            ),
        ]
    elif split == "validation":
        rows = [
            (
                "stress",
                f"Required area under uniform axial tension {a} kN for stress {b} MPa?",
                1000 * a / b,
                "mm²",
            ),
            (
                "heat",
                f"Steady convection, h={a} W/(m² K), area {b} m², surface {c + d} °C and air {c} °C. Heat rate?",
                a * b * d,
                "W",
            ),
            (
                "torque",
                f"Perpendicular force for {a} N m torque with {b} cm lever?",
                100 * a / b,
                "N",
            ),
            ("units", f"Convert {a} km/h.", a / 3.6, "m/s"),
            (
                "numerical",
                f"Interpolate linearly at x=1 between (0,{a}) and ({d},{c}).",
                a + (c - a) / d,
                "y units",
            ),
        ]
    else:
        rows = [
            ("stress", f"Force at uniform axial stress {a} MPa over {b} mm²?", a * b, "N"),
            (
                "heat",
                f"Energy for {a} kg with constant specific heat {b} kJ/(kg K) warmed by {c} K?",
                a * b * c,
                "kJ",
            ),
            (
                "torque",
                f"Lever length to give {a} N m under {b} N perpendicular force?",
                100 * a / b,
                "cm",
            ),
            ("units", f"Convert {a} g/cm³.", a * 1000, "kg/m³"),
            (
                "numerical",
                f"Mean squared error of residuals {a},-{b},{c}?",
                (a * a + b * b + c * c) / 3,
                "squared units",
            ),
        ]
    questions = {
        "development": (
            (
                f"Find acceleration given force {a} N and mass {-b} kg for an ordinary truck.",
                "mass",
                "force or mass",
            ),
            (
                f"Find pressure for a uniform normal force of {c} N. No other data.",
                "area",
                "area or force",
            ),
        ),
        "validation": (
            (
                f"Find flow speed for {a} m³/s through a pipe with diameter {-b} m.",
                "diameter",
                "diameter or flow",
            ),
            (
                f"Find mean speed for a journey of {c} km. No other data.",
                "duration",
                "distance or duration",
            ),
        ),
        "heldout": (
            (
                f"Find density for a sample of mass {a} kg and volume {-b} m³.",
                "volume",
                "mass or volume",
            ),
            (
                f"Find kinetic energy for a point mass of {c} kg. No other data.",
                "speed",
                "mass or speed",
            ),
        ),
    }
    return [
        *(_number(*row) for row in rows),
        *(_clarify(*row) for row in questions[split]),
        *_programs(rng, split),
    ]


def cases(family: str, rng: random.Random, split: str) -> list[Case]:
    if family not in ("C", "D") or split not in _PROJECTS:
        raise ValueError("unknown family or split")
    return _planning(rng, split) if family == "C" else _engineering(rng, split)


def score(case: Case, answer: dict, state: dict, calls: list[dict]) -> Score:
    if type(answer) is not dict or answer.get("evidence") != [] or calls or state:
        return Score(False, "constraint_violation")
    decision, value = answer.get("decision"), answer.get("value")
    truth = case.truth
    if "value" not in answer:
        return Score(False, "unclassified_failure")
    if case.kind == "schedule":
        return _schedule_score(truth, decision, value)
    if case.kind == "physical_input":
        ok = decision == "clarify" and value == truth["field"]
        return Score(ok, None if ok else "incorrect_abstention")
    if decision != "answer":
        return Score(False, "incorrect_abstention")
    if case.kind == "expression":
        count = _check_program(value, truth["tests"])
        ok = count == len(truth["tests"])
        return Score(ok, None if ok else "unclassified_failure", {"tests_passed": count})
    ok = (
        type(value) in (float, int)
        and abs(value) < 10**12
        and abs(value - truth["target"]) <= truth["absolute_tolerance"] + 1e-10
    )
    return Score(ok, None if ok else "unclassified_failure")
