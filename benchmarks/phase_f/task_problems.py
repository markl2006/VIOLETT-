"""Controlled mathematical, engineering and optimization workload templates."""

import itertools
from decimal import Decimal
from random import Random

from .references import logic_models, schedule_optimum, selection_optimum
from .schema import Case, canonical


def reasoning(rng: Random, d: int, split: str):
    n = d + 2
    rows = [(rng.randint(2, 8), rng.randint(3, 12)) for _ in range(n)]
    loss = rng.randint(1, min(q * p for q, p in rows))
    text = "; ".join(f"{q} boxes of {p} fasteners" for q, p in rows)
    yield Case(
        "balance",
        f"Fictional repair shop inventory: {text}. Remove {loss} damaged fasteners, then reserve {d} kits of 3. How many remain? Give one integer.",
        {
            "validator": "exact",
            "value": sum(q * p for q, p in rows) - loss - 3 * d,
            "inputs": {"rows": rows, "loss": loss, "kits": d},
        },
    )
    variables = [f"p{i}" for i in range(d + 2)]
    clauses = []
    for _ in range(2 * d + 2):
        a, b = rng.sample(variables, 2)
        clauses.append(
            [("!" if rng.randrange(2) else "") + a, ("!" if rng.randrange(2) else "") + b]
        )
    data = {"variables": variables, "clauses": clauses}
    yield Case(
        "logic",
        "Count all satisfying Boolean assignments. Clauses are ORs and every clause must hold; ! means NOT. Unmentioned values may be true or false. Return integer count. "
        + canonical(data),
        {"validator": "exact", "value": len(logic_models(data))},
        constraints={"kind": "logic", **data},
    )
    order = rng.sample([f"parcel-{i}" for i in range(n)], n)
    edges = list(itertools.pairwise(order))
    rng.shuffle(edges)
    yield Case(
        "deduction",
        "Arrange each parcel exactly once, earliest to latest. Each [a,b] means a must precede b. Return an array of parcel IDs. "
        + canonical({"parcels": sorted(order), "before": edges}),
        {"validator": "exact", "value": order},
        constraints={"kind": "ordering", "items": sorted(order), "edges": edges},
    )
    lo = rng.randint(2, 6)
    hi = lo + d + 2
    conditions = [[">=", lo], ["<=", hi], ["!=", rng.randint(lo, hi)]]
    if d == 4:
        conditions.append(["<", lo])
    if split == "validation":
        conditions.append(["!=", hi])
    comparisons = {
        ">=": lambda x, y: x >= y,
        "<=": lambda x, y: x <= y,
        "!=": lambda x, y: x != y,
        "<": lambda x, y: x < y,
    }
    value = [x for x in range(21) if all(comparisons[op](x, y) for op, y in conditions)]
    yield Case(
        "constraints",
        "Find every integer x in 0..20 satisfying all conditions. Return sorted integer array, empty if inconsistent. "
        + canonical(conditions),
        {"validator": "exact", "value": value},
        constraints={"kind": "integer_constraints", "domain": [0, 20], "conditions": conditions},
    )


def engineering(rng: Random, d: int, split: str):
    layers = [
        {"thickness_m": rng.randint(1, 5) / 100, "k_W_mK": rng.randint(2, 12)} for _ in range(d + 1)
    ]
    area = rng.randint(1, 4) / 10
    delta = rng.randint(15, 60)
    resistance = sum(
        Decimal(str(x["thickness_m"])) / (Decimal(str(x["k_W_mK"])) * Decimal(str(area)))
        for x in layers
    )
    target = float(Decimal(delta) / resistance)
    yield Case(
        "thermal",
        "Ideal steady one-dimensional conduction through perfectly contacting series layers. Neglect contact and convection resistance. Area is constant. Return heat rate in W rounded to 0.1 W; supplied inputs are exact idealizations. "
        + canonical({"layers": layers, "area_m2": area, "temperature_difference_K": delta}),
        {
            "validator": "numeric",
            "target": target,
            "absolute_tolerance": 0.050000001,
            "unit": "W",
            "reference": {
                "formula": "thermal_series",
                "layers": layers,
                "area": area,
                "delta": delta,
            },
        },
    )
    segments = [
        {
            "length_m": rng.randint(1, 4),
            "area_mm2": rng.randint(20, 80),
            "E_GPa": rng.randint(60, 210),
        }
        for _ in range(d + 1)
    ]
    force = rng.randint(2, 9) * 1000
    target = float(
        sum(
            Decimal(force)
            * Decimal(x["length_m"])
            * Decimal(1000)
            / (Decimal(x["area_mm2"]) * Decimal(x["E_GPa"]) * Decimal(1000))
            for x in segments
        )
    )
    yield Case(
        "elasticity",
        "Axially loaded series rod, linear elastic, uniform axial tensile force in all segments. Return total elongation in mm rounded to 0.001 mm; ignore self-weight and temperature. All inputs exact. "
        + canonical({"force_N": force, "segments": segments}),
        {
            "validator": "numeric",
            "target": target,
            "absolute_tolerance": 0.000500001,
            "unit": "mm",
            "reference": {"formula": "elastic_series", "force": force, "segments": segments},
        },
    )
    xs = [0]
    for _ in range(d + 2):
        xs.append(xs[-1] + rng.randint(1, 3))
    samples = [(x, rng.randint(1, 15)) for x in xs]
    target = sum((xb - xa) * (ya + yb) / 2 for (xa, ya), (xb, yb) in itertools.pairwise(samples))
    yield Case(
        "integration",
        "Integrate the piecewise-linear flow-rate curve using each adjacent pair of samples. Time in seconds; flow in L/s. Return volume in litres rounded to 0.01 L. Samples exact. "
        + canonical(samples),
        {
            "validator": "numeric",
            "target": target,
            "absolute_tolerance": 0.005000001,
            "unit": "L",
            "reference": {"formula": "trapezoid", "samples": samples},
        },
    )
    repeats = d + 1
    offset = rng.randint(1, 9)
    mode = "ceil" if split == "development" else "padding"
    if mode == "ceil":
        description = f"Return ({repeats} times the number of y-seat buses needed for x people) plus {offset}."
        expression = f"((x+y-1)//y)*{repeats}+{offset}"
        reference = lambda x, y: sum(1 for start in range(0, x, y)) * repeats + offset
    else:
        description = f"Return ({repeats} times unused positions in the final y-slot block holding x items) plus {offset}. Exact blocks and x=0 have zero unused positions."
        expression = f"((y-x%y)%y)*{repeats}+{offset}"
        reference = lambda x, y: next(k for k in range(y) if (x + k) % y == 0) * repeats + offset
    # The advertised finite input domain is exhausted, not merely sampled.
    tests = [(x, y, reference(x, y)) for x in range(101) for y in range(1, 101)]
    yield Case(
        "program",
        "Repair this arithmetic routine. "
        + description
        + " Return one Python integer expression string using x (0..100), y (1..100), integer literals0..100, + - * // %, parentheses; no calls, attributes, powers, division or code execution. Max160 chars/80AST nodes.",
        {"validator": "expression", "tests": tests, "reference_expression": expression},
    )


def planning(rng: Random, d: int, split: str):
    for kind in ("schedule", "repair"):
        n = d + 2
        names = [f"job-{i}" for i in range(n)]
        cursor = 0
        jobs = {}
        edges = []
        for i, key in enumerate(names):
            length = rng.randint(1, 2)
            jobs[key] = {
                "duration": length,
                "release": max(0, cursor - rng.randint(0, 2)),
                "deadline": cursor + length + 2,
                "resource": f"crew-{i % 2}",
            }
            if i and (i % 2 or split == "validation"):
                edges.append([names[i - 1], key])
            cursor += length
        blocked = {}
        if kind == "repair":
            # Explicit repair: unavailable crew before slot 1. A shifted serial
            # witness remains feasible; optimum is independently enumerated.
            blocked = {"crew-0": [[0, 1]]}
            for row in jobs.values():
                row["release"] += 1
                row["deadline"] += 1
        data = {
            "kind": "schedule",
            "jobs": jobs,
            "edges": edges,
            "blocked": blocked,
            "objective": "makespan",
        }
        optimum, witness = schedule_optimum(data)
        question = (
            "An earlier proposal is invalid after the crew outage. Replan from the updated table. "
            if kind == "repair"
            else ""
        )
        question += 'Minimize latest finish. Jobs use integer starts, cannot be interrupted; each crew handles one job at a time. Edges require predecessor finish <= successor start; blocked intervals are half-open. Return {"schedule":[{"job":ID,"start":INTEGER},...]}, one row per job. If impossible use decision impossible and null. '
        yield Case(
            kind,
            question + canonical(data),
            {
                "validator": "schedule",
                "optimum": optimum,
                "witness": witness,
                "decision": "answer" if optimum is not None else "impossible",
            },
            constraints=data,
        )
    n = d + 3
    items = {
        f"kit-{i}": {
            "cost": rng.randint(1, 5),
            "benefit": rng.randint(2, 12),
            "resources": {"bench": rng.randint(1, 3), "power": rng.randint(1, 3)},
        }
        for i in range(n)
    }
    data = {
        "kind": "selection",
        "items": items,
        "capacity": {"bench": d + 3, "power": d + 4},
        "budget": 2 * d + 3,
        "required": [],
        "incompatible": [["kit-0", "kit-1"]],
        "objective": "benefit",
    }
    optimum, witness = selection_optimum(data)
    yield Case(
        "allocation",
        'Choose kits maximizing total benefit within budget and every resource capacity; incompatible pairs cannot both be selected. Return {"selected":[IDs]}; any optimal set accepted. '
        + canonical(data),
        {"validator": "selection", "optimum": optimum, "witness": witness},
        constraints=data,
    )
    # Individually valid duration windows but a genuine cycle makes all jobs impossible.
    jobs = {
        f"step-{i}": {
            "duration": rng.randint(1, 3),
            "release": 0,
            "deadline": d + 6,
            "resource": f"crew-{i % 2}",
        }
        for i in range(d + 2)
    }
    keys = list(jobs)
    edges = [[keys[i], keys[(i + 1) % len(keys)]] for i in range(len(keys))]
    data = {
        "kind": "schedule",
        "jobs": jobs,
        "edges": edges,
        "blocked": {},
        "objective": "makespan",
    }
    yield Case(
        "impossible",
        "Every listed job is required. Apply these finish-before-start dependencies and integer windows. Return an optimal schedule, or decision impossible with null if none exists. "
        + canonical(data),
        {"validator": "schedule", "optimum": None, "witness": None, "decision": "impossible"},
        constraints=data,
    )
