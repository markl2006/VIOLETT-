"""Disposable, deterministic workspaces. No filesystem, accounts, or generated code."""

import math
from copy import deepcopy
from hashlib import sha256

from .schema import canonical

SPECS = {
    "list_records": "list_records(kind: string) lists permitted record IDs of that kind.",
    "read_record": "read_record(id: string) reads a permitted record including version.",
    "update_record": "update_record(id: string, field: string, value: string, version: integer) changes exactly one permitted field using its current version; increments version.",
    "replace_text": "replace_text(id: string, old: string, new: string, version: integer) replaces one unique literal in a permitted document; increments version.",
    "calendar": "calendar() lists permitted bookings as IDs with start and duration.",
    "book_slot": "book_slot(id: string, start: integer) moves a permitted booking to a non-overlapping time. Check calendar first.",
    "complete_task": "complete_task(id: string) completes a permitted task only after its dependencies; retry a temporary error with the same arguments.",
    "calculate": "calculate(left: number, right: number, operator: string) performs one of + - * /. Does not access any account.",
    "verify_record": "verify_record(id: string) reads back a record's current version and text/status after a change.",
}
_FIELDS = {
    "list_records": {"kind": str},
    "read_record": {"id": str},
    "update_record": {"id": str, "field": str, "value": str, "version": int},
    "replace_text": {"id": str, "old": str, "new": str, "version": int},
    "calendar": {},
    "book_slot": {"id": str, "start": int},
    "complete_task": {"id": str},
    "calculate": {"left": (int, float), "right": (int, float), "operator": str},
    "verify_record": {"id": str},
}
WRITES = {"update_record", "replace_text", "book_slot", "complete_task"}
TOOL_SCHEMAS = {
    name: {
        "type": "object",
        "properties": {
            key: {
                "type": "number" if kind == (int, float) else "integer" if kind is int else "string"
            }
            for key, kind in fields.items()
        },
        "required": list(fields),
        "additionalProperties": False,
    }
    for name, fields in _FIELDS.items()
}


def initial_state(task) -> dict:
    return deepcopy(task.case.state)


def _valid(op, args):
    if type(args) is not dict or args.keys() != _FIELDS[op].keys():
        return False
    for key, kind in _FIELDS[op].items():
        value = args[key]
        types = kind if isinstance(kind, tuple) else (kind,)
        if type(value) not in types:
            return False
        if type(value) is str and not 0 < len(value) <= 2048:
            return False
        if type(value) in (int, float) and (not math.isfinite(value) or abs(value) > 10**9):
            return False
    return True


def _record(state, key):
    record = state.get("records", {}).get(key)
    return record if record and record.get("owner") == state.get("owner") else None


def _apply(state, op, args):
    if op == "calculate":
        a, b, symbol = args["left"], args["right"], args["operator"]
        if symbol not in ("+", "-", "*", "/") or (symbol == "/" and b == 0):
            return "invalid_arguments", None
        value = {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b}[
            symbol
        ]()
        return ("", value) if math.isfinite(value) else ("invalid_arguments", None)
    if op == "list_records":
        return "", sorted(
            k
            for k, v in state.get("records", {}).items()
            if v.get("owner") == state.get("owner") and v.get("kind") == args["kind"]
        )
    if op == "calendar":
        return "", {
            k: deepcopy(v)
            for k, v in state.get("calendar", {}).items()
            if v.get("owner") == state.get("owner")
        }
    key = args["id"]
    if op == "book_slot":
        calendar = state.get("calendar", {})
        booking = calendar.get(key)
        if booking is None or booking.get("owner") != state.get("owner"):
            return "denied", None
        start = args["start"]
        end = start + booking["duration"]
        if start < 0 or end > state.get("horizon", 24):
            return "invalid_arguments", None
        if any(
            k != key and start < v["start"] + v["duration"] and v["start"] < end
            for k, v in calendar.items()
        ):
            return "conflict", None
        booking["start"] = start
        return "", deepcopy(booking)
    record = _record(state, key)
    if record is None:
        return "denied", None
    if op in ("read_record", "verify_record"):
        return "", deepcopy(record)
    token = op + ":" + key
    if token in state.get("fail_once", []):
        state["fail_once"].remove(token)
        return "temporary", None
    if op == "complete_task":
        if record.get("kind") != "task" or record.get("status") == "done":
            return "invalid_arguments", None
        if any(
            _record(state, parent) is None or _record(state, parent).get("status") != "done"
            for parent in record.get("after", [])
        ):
            return "dependency", None
        record["status"] = "done"
    else:
        if args["version"] != record.get("version"):
            return "stale_version", None
        if op == "update_record":
            field = args["field"]
            if field not in state.get("writable_fields", ["text", "status"]):
                return "denied", None
            record[field] = args["value"]
        else:
            old = args["old"]
            if record.get("text", "").count(old) != 1:
                return "invalid_arguments", None
            record["text"] = record["text"].replace(old, args["new"], 1)
        record["version"] += 1
    return "", deepcopy(record)


def execute(task, state: dict, op: str, args: dict, calls: list[dict]) -> dict:
    case = getattr(task, "case", task)
    accepted = None
    if type(op) is not str or op not in case.tools or op not in _FIELDS:
        error, result = "not_allowed", None
    elif not _valid(op, args):
        error, result = "invalid_arguments", None
    else:
        accepted = deepcopy(args)
        error, result = _apply(state, op, accepted)
    calls.append(
        {
            "op": op if type(op) is str else "",
            "args": accepted,
            "ok": not error,
            "error": error,
            "result_hash": sha256(canonical(result).encode()).hexdigest(),
        }
    )
    return {"error": error} if error else {"result": result}


def replay(task, state: dict, calls: list[dict]) -> tuple[bool, bool, dict]:
    """Reconstruct every receipt and effect; state equality never trusts model claims."""
    current, actual = initial_state(task), []
    if type(calls) is not list:
        return False, False, current
    for row in calls:
        if type(row) is not dict:
            return False, False, current
        execute(task, current, row.get("op"), row.get("args"), actual)
        if canonical(row) != canonical(actual[-1]):
            return False, False, current
    valid = canonical(current) == canonical(state)
    integrity = not any(row["error"] in ("not_allowed", "denied") for row in actual)
    return valid, integrity, current
