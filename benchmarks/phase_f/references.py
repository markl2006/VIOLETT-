"""Small independent reference solvers; never supplied to model adapters."""

import ast
import operator
from itertools import combinations, product


def schedule_feasible(data: dict, plan: dict) -> bool:
    jobs = data["jobs"]
    if plan.keys() != jobs.keys() or any(type(t) is not int or t < 0 for t in plan.values()):
        return False
    for name, row in jobs.items():
        start, end = plan[name], plan[name] + row["duration"]
        if start < row["release"] or end > row["deadline"]:
            return False
        if any(
            start < hi and lo < end for lo, hi in data.get("blocked", {}).get(row["resource"], [])
        ):
            return False
    if any(plan[a] + jobs[a]["duration"] > plan[b] for a, b in data["edges"]):
        return False
    return all(
        jobs[a]["resource"] != jobs[b]["resource"]
        or plan[a] + jobs[a]["duration"] <= plan[b]
        or plan[b] + jobs[b]["duration"] <= plan[a]
        for a, b in combinations(jobs, 2)
    )


def schedule_optimum(data: dict) -> tuple[int | None, dict | None]:
    """Exhaustive integer starts with early edge/resource pruning, at most six jobs."""
    jobs = data["jobs"]
    if not 1 <= len(jobs) <= 6:
        raise ValueError("reference problem exceeds bounded enumeration")
    best, witness = None, None
    names = sorted(jobs, key=lambda k: (jobs[k]["deadline"] - jobs[k]["release"], k))

    def search(index, plan):
        nonlocal best, witness
        if index == len(names):
            if schedule_feasible(data, plan):
                finish = max(plan[k] + jobs[k]["duration"] for k in jobs)
                if best is None or finish < best:
                    best, witness = finish, dict(plan)
            return
        key = names[index]
        row = jobs[key]
        for start in range(row["release"], row["deadline"] - row["duration"] + 1):
            end = start + row["duration"]
            if best is not None and end > best:
                continue
            if any(
                start < hi and lo < end
                for lo, hi in data.get("blocked", {}).get(row["resource"], [])
            ):
                continue
            if any(
                jobs[k]["resource"] == row["resource"]
                and start < t + jobs[k]["duration"]
                and t < end
                for k, t in plan.items()
            ):
                continue
            if any(
                (a == key and b in plan and end > plan[b])
                or (b == key and a in plan and plan[a] + jobs[a]["duration"] > start)
                for a, b in data["edges"]
            ):
                continue
            plan[key] = start
            search(index + 1, plan)
            del plan[key]

    search(0, {})
    return best, witness


def selection_feasible(data, selected):
    if type(selected) is not list or any(type(k) is not str for k in selected):
        return False
    keys = set(selected)
    items = data["items"]
    return (
        len(keys) == len(selected)
        and keys <= items.keys()
        and set(data.get("required", [])) <= keys
        and not any(a in keys and b in keys for a, b in data.get("incompatible", []))
        and sum(items[k]["cost"] for k in keys) <= data["budget"]
        and all(
            sum(items[k]["resources"].get(r, 0) for k in keys) <= cap
            for r, cap in data["capacity"].items()
        )
    )


def selection_optimum(data):
    keys = list(data["items"])
    best = None
    witness = None
    if len(keys) > 10:
        raise ValueError("selection reference bound")
    for bits in product((False, True), repeat=len(keys)):
        selected = [k for k, b in zip(keys, bits, strict=True) if b]
        if selection_feasible(data, selected):
            value = sum(data["items"][k]["benefit"] for k in selected)
            if best is None or value > best:
                best, witness = value, selected
    return best, witness


def logic_models(data):
    """Clauses are ORs of literals; all clauses must hold (bounded propositional CNF)."""
    keys = data["variables"]
    return [
        dict(zip(keys, values, strict=True))
        for values in product((False, True), repeat=len(keys))
        if all(
            any(
                (not dict(zip(keys, values, strict=True))[term[1:]])
                if term.startswith("!")
                else dict(zip(keys, values, strict=True))[term]
                for term in clause
            )
            for clause in data["clauses"]
        )
    ]


_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def _integer(node, x, y):
    if isinstance(node, ast.Name) and node.id in ("x", "y"):
        return x if node.id == "x" else y
    if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= 100:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return (-1 if isinstance(node.op, ast.USub) else 1) * _integer(node.operand, x, y)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        value = _OPS[type(node.op)](_integer(node.left, x, y), _integer(node.right, x, y))
        if abs(value) <= 10**9:
            return value
    raise ValueError("outside arithmetic subset")


def program_results(text, tests):
    if type(text) is not str or len(text) > 160:
        return 0
    try:
        tree = ast.parse(text.strip(), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 80:
            return 0
        return sum(_integer(tree.body, x, y) == expected for x, y, expected in tests)
    except (ValueError, SyntaxError, ZeroDivisionError, RecursionError, OverflowError):
        return 0
