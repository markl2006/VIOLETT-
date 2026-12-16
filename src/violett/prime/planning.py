"""Turn explicit user requests into inspectable, finite completion contracts."""

import json
import re
from dataclasses import dataclass
from enum import StrEnum

from .skills import SkillRegistry
from .types import BrainRequest, Intent, ToolCall, UserContext


class Route(StrEnum):
    ANSWER = "answer"
    TOOLS = "tools"
    FORGE = "forge"
    INVESTIGATION = "investigation"  # Trusted host only. Never emitted by plan().
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Plan:
    intent: Intent
    route: Route
    criteria: str
    calls: tuple[ToolCall, ...] = ()
    skill: str = ""


_SIGNALS = (
    (Intent.AUTOMATION, r"^(?:every|schedule|automate|remind me)\b"),
    (Intent.OBJECTIVE, r"^(?:goal|objective|my (?:long.term )?goal)\b"),
    (
        Intent.PROJECT,
        r"^(?:project|start a project|/forge|research|develop|implement|build|engineer|experiment)\b",
    ),
    (Intent.TASK, r"^(?:/|add\b|calculate\b|create\b|send\b|run\b|write\b|delete\b|draft\b)"),
)


def _command(text: str) -> str:
    return re.sub(
        r"^(?:please\s+)?(?:(?:can|could|would) you\s+(?:please\s+)?)?",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )


def classify(text: str) -> Intent:
    text = _command(text).casefold()
    return next((kind for kind, pattern in _SIGNALS if re.match(pattern, text)), Intent.QUESTION)


def _arguments(pairs: list[tuple[str, object]]) -> dict[str, str | int | bool]:
    result = {}
    for key, value in pairs:
        if key in result or not isinstance(value, (str, int, bool)):
            raise ValueError("Expected unique, scalar arguments")
        key.encode("utf-8")
        if isinstance(value, str):
            value.encode("utf-8")
        result[key] = value
    return result


def _explicit_call(text: str) -> ToolCall | None:
    match = re.fullmatch(
        r"/?add\s+(-?\d{1,16})(?:\s+and)?\s+(-?\d{1,16})[.!?]?", text, re.IGNORECASE
    )
    if match:
        return ToolCall("add", {"a": int(match[1]), "b": int(match[2])})
    if text.startswith("/tool "):
        try:
            _, name, raw = text.split(maxsplit=2)
            arguments = json.loads(raw, object_pairs_hook=_arguments)
        except (ValueError, RecursionError):
            return None
        if isinstance(arguments, dict) and re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", name):
            return ToolCall(name, arguments)
    return None


def plan(user: UserContext, request: BrainRequest, registry: SkillRegistry) -> Plan:
    text = _command(request.text)
    kind = classify(request.text)
    if kind is Intent.QUESTION:
        return Plan(kind, Route.ANSWER, "Deliver a nonempty, uninterrupted answer.")
    if kind is Intent.PROJECT and re.match(
        r"^(?:/forge|research|develop|implement|build|engineer|experiment)\s+\S",
        text,
        re.IGNORECASE,
    ):
        return Plan(
            kind, Route.FORGE, "Review the artifact, sources and passing acceptance checks."
        )
    skill = registry.select(user, None, text)
    if skill:
        return Plan(
            skill.intent, Route.TOOLS, f"Verify each step of {skill.key}.", skill.calls, skill.key
        )
    if call := _explicit_call(text):
        return Plan(
            kind, Route.TOOLS, "Verify the result against the requested arguments.", (call,)
        )
    if (
        kind is Intent.TASK
        and not text.startswith("/")
        and re.match(r"^(?:calculate|write|draft|create|add)\b", text, re.IGNORECASE)
    ):
        return Plan(kind, Route.ANSWER, "Answer the request using verified evidence for actions.")
    return Plan(kind, Route.BLOCKED, "Needs an approved workflow or a valid command.")
