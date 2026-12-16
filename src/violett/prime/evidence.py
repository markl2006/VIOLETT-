"""Check claims covered by host contracts before releasing assistant text."""

import json
import re
from decimal import Decimal

from .actions import ActionError, ActionGateway
from .dialogue import Step
from .work import Job

_ACTION_CLAIM = re.compile(
    r"\b(?:(?:i|we)(?:['’]ve| have)?|(?:was|were|has been|have been)|"
    r"(?:email|message|draft|file|payment|order|appointment))\s+(?:successfully\s+)?"
    r"(sent|emailed|published|deleted|saved|drafted|scheduled|deployed|purchased|transferred)\b",
    re.IGNORECASE,
)
_PERCENT = re.compile(
    r"\bpercent(?:age)?\s+(?:increase|growth|change|decrease)|%\s+change", re.IGNORECASE
)
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?!\w)")
_RATE = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)
_FROM_TO = re.compile(r"\bfrom\s+([-+]?\d+)\s+to\s+([-+]?\d+)(?!\w|[.,]\d)", re.IGNORECASE)
_DECLINE = re.compile(r"\b(?:decreas\w*|drop\w*|declin\w*|fell|down|lower)\b", re.IGNORECASE)
_GROWTH = re.compile(r"\b(?:increas\w*|growth|rose|up|higher)\b", re.IGNORECASE)


def _numbers(text: str) -> list[Decimal]:
    return [Decimal(n) for n in _NUMBER.findall(text)]


def _matches(value: Decimal, expected: Decimal) -> bool:
    # Accept rounding to two or more decimal places. Never round an integer operand.
    if value == expected:
        return True
    places = max(2, len(str(value).partition(".")[2]))
    return abs(value - expected) <= Decimal("0.5").scaleb(-places)


def _observations(name: str, raw: str) -> list[dict[str, str]]:
    if name not in {"read_note", "search_notes"}:
        return []
    data = json.loads(raw)
    if "error" in data:
        return []
    return [data] if name == "read_note" else list(data["notes"])


def _check_inputs(job: Job, calculation: Step) -> None:
    args = calculation.call.arguments
    operands = (Decimal(str(args["left"])), Decimal(str(args["right"])))
    ordered = _FROM_TO.search(job.request.text)
    if ordered and operands != tuple(map(Decimal, ordered.groups())):
        raise ActionError("ungrounded_inputs")
    # Only evidence available when the proposal was made can justify the inputs.
    inputs = _numbers(job.request.text)
    records = []
    for block in job.dialogue.background:
        if block.source:
            records.append(json.loads(block.record))
        for message in block.messages:
            if message.role == "user" and not message.background:
                inputs.extend(_numbers(message.content))
            elif message.role == "tool":
                records.extend(_observations(message.tool_name, message.content))
    for step in job.dialogue.steps:
        if step.result and step.round < calculation.round:
            records.extend(_observations(step.call.name, step.result))
    for record in records:
        if record["status"] == "confirmed":
            values = _numbers(record["text"])
            inputs.extend(values)
            if set(operands).intersection(values) and record["source"] not in job.sources:
                job.sources += (record["source"],)
    if any(value not in inputs for value in operands):
        raise ActionError("ungrounded_inputs")


def _check_percentage(text: str, expected: Decimal) -> None:
    rates = [Decimal(n) for n in _RATE.findall(text)]
    if (expected > 0 and _DECLINE.search(text)) or (expected < 0 and _GROWTH.search(text)):
        raise ActionError("unverified_calculation")
    if expected < 0 and _DECLINE.search(text):
        rates = [-abs(rate) for rate in rates]
    if not rates or any(not _matches(rate, expected) for rate in rates):
        raise ActionError("unverified_calculation")


def check_answer(job: Job, gateway: ActionGateway, text: str) -> None:
    steps = job.dialogue.steps
    if steps and steps[-1].error:
        raise ActionError(steps[-1].error)
    receipts = {fact for step in steps if step.result for fact in gateway.confirmations(step.call)}
    for claim in _ACTION_CLAIM.finditer(text):
        if claim[1].lower() not in receipts:
            raise ActionError("unverified_action")

    last = next(
        (s for s in reversed(steps) if s.result and s.call.name in {"add", "calculate"}), None
    )
    if last and last.call.arguments.get("operation") == "percent_change":
        _check_inputs(job, last)
        _check_percentage(text, Decimal(str(json.loads(last.result)["result"])))
        return
    if _PERCENT.search(job.request.text) and (
        _RATE.search(text) or (_numbers(text) and not text.rstrip().endswith("?"))
    ):
        raise ActionError("missing_calculation")
    if last:
        raw = last.result if last.call.name == "add" else json.loads(last.result)["result"]
        if not any(_matches(value, Decimal(str(raw))) for value in _numbers(text)):
            raise ActionError("unverified_calculation")
