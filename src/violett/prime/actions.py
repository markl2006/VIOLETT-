"""Trusted tool registration, authorization and independent result checks."""

import asyncio
import hashlib
import json
import math
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from .types import ToolCall, UserContext

Arguments = Mapping[str, str | int | bool]
Handler = Callable[[UserContext, Arguments, str], Awaitable[str]]
Verifier = Callable[[Arguments, str], bool]
Input = type[str] | type[int] | type[bool] | tuple[str, ...]


class Operation(StrEnum):
    OBSERVE = "observe"
    DRAFT = "draft"
    EXECUTE = "execute"


class ActionError(Exception):
    """Only the error code crosses the tool boundary."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Tool:
    """A PRIME-only tool with a scalar input schema and plain text output."""

    name: str
    description: str
    inputs: Mapping[str, Input]
    invoke: Handler
    verify: Verifier
    operation: Operation = Operation.OBSERVE
    scopes: frozenset[str] = frozenset()
    reversible: bool = False
    outbound: bool = False
    side_effects: str = "none"
    timeout: float = 3.0
    confirmations: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.operation, Operation):
            raise ValueError("Invalid tool manifest")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("Invalid tool timeout")
        if self.inputs.keys() & {"uid", "user_id", "session_id", "project"}:
            raise ValueError("Identity and project are supplied by the host")
        for kind in self.inputs.values():
            if isinstance(kind, tuple):
                if not kind or not all(type(v) is str for v in kind):
                    raise ValueError("Expected a nonempty string enumeration")
            elif kind not in (str, int, bool):
                raise ValueError("Unsupported input schema")
        # A verifier may attest to specific actions. Tool names are never proof of delivery.
        if self.confirmations and (
            self.operation == Operation.OBSERVE
            or (
                self.operation == Operation.DRAFT and not self.confirmations <= {"saved", "drafted"}
            )
        ):
            raise ValueError("Confirmation exceeds tool authority")
        object.__setattr__(self, "confirmations", frozenset(self.confirmations))
        object.__setattr__(self, "inputs", MappingProxyType(dict(self.inputs)))
        object.__setattr__(self, "scopes", frozenset(self.scopes))

    def definition(self) -> dict[str, object]:
        """Generate the model-facing schema from the same types used at dispatch."""
        types: dict[type, str] = {str: "string", int: "integer", bool: "boolean"}
        properties = {
            name: {"type": "string", "enum": list(kind)}
            if isinstance(kind, tuple)
            else {"type": types[kind]}
            for name, kind in self.inputs.items()
        }
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            },
        }

    def validate(self, arguments: Arguments) -> Arguments:
        if not isinstance(arguments, Mapping):
            raise ActionError("invalid_arguments")
        snapshot = dict(arguments)
        if snapshot.keys() != self.inputs.keys():
            raise ActionError("invalid_arguments")
        for name, value in snapshot.items():
            # bool is an int subclass. A schema must distinguish true from 1.
            kind = self.inputs[name]
            if isinstance(kind, tuple):
                if type(value) is not str or value not in kind:
                    raise ActionError("invalid_arguments")
            elif type(value) is not kind:
                raise ActionError("invalid_arguments")
            if isinstance(value, int) and value.bit_length() > 63:
                raise ActionError("invalid_arguments")
            if isinstance(value, str) and len(value) > 4096:
                raise ActionError("invalid_arguments")
        return MappingProxyType(snapshot)


@dataclass(frozen=True)
class Grant:
    name: str
    scopes: frozenset[str] = frozenset()
    automatic: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "scopes", frozenset(self.scopes))


@dataclass(frozen=True)
class Decision:
    needs_approval: bool
    preview: str
    digest: str


def _digest(data: object) -> str:
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def args_hash(call: ToolCall) -> str:
    """Correlate audit events without writing the argument values to logs."""
    return _digest([call.name, dict(call.arguments)])


class ActionGateway:
    """Grants are supplied by the host. Tool discovery never issues a grant."""

    def __init__(self, tools: Iterable[Tool], grants: Mapping[str, Iterable[Grant]]) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError("Duplicate tool")
            self._tools[tool.name] = tool
        self._grants: dict[tuple[str, str], Grant] = {}
        for uid, entries in grants.items():
            for grant in entries:
                key = (uid, grant.name)
                if key in self._grants:
                    raise ValueError("Duplicate tool grant")
                self._grants[key] = grant

    def _grant(self, user: UserContext, tool: Tool) -> Grant | None:
        grant = self._grants.get((user.uid, tool.name))
        return grant if grant and tool.scopes <= grant.scopes else None

    def describe(self, user: UserContext) -> tuple[str, ...]:
        return tuple(t.name for t in self._tools.values() if self._grant(user, t))

    def permissions(self, user: UserContext) -> tuple[tuple[str, tuple[str, ...], str], ...]:
        return tuple(
            (t.name, tuple(sorted(t.scopes)), t.operation.value)
            for t in self._tools.values()
            if self._grant(user, t)
        )

    def definitions(
        self, user: UserContext, *, allowed: tuple[str, ...] | None = None
    ) -> tuple[dict[str, object], ...]:
        return tuple(
            self._tools[name].definition()
            for name in self.describe(user)
            if allowed is None or name in allowed
        )

    def consequential(self, call: ToolCall) -> bool:
        """Classify a proposed operation independently of its caller's authority."""
        tool = self._tools.get(call.name) if type(call.name) is str else None
        if tool is None:
            raise ActionError("not_allowed")
        return tool.operation != Operation.OBSERVE or tool.outbound or tool.side_effects != "none"

    def confirmations(self, call: ToolCall) -> frozenset[str]:
        return self._tools[call.name].confirmations

    def _authorize(
        self, user: UserContext, call: ToolCall, tainted: bool
    ) -> tuple[Tool, Arguments, Decision]:
        if type(call.name) is not str:
            raise ActionError("not_allowed")
        tool = self._tools.get(call.name)
        if tool is None or not (grant := self._grant(user, tool)):
            raise ActionError("not_allowed")
        arguments = tool.validate(call.arguments)
        consequential = (
            tool.operation == Operation.EXECUTE
            or tool.outbound
            or (tool.operation == Operation.OBSERVE and tool.side_effects != "none")
        )
        automatic = grant.automatic and tool.reversible and not tainted
        preview = json.dumps(
            {
                "tool": tool.name,
                "project": user.project,
                "arguments": dict(arguments),
                "operation": tool.operation,
                "effects": tool.side_effects,
                "confirms": sorted(tool.confirmations),
                "outbound": tool.outbound,
                "scopes": sorted(tool.scopes),
                "reversible": tool.reversible,
            },
            sort_keys=True,
        )
        digest = _digest([user.uid, user.session_id, preview, tainted])
        return tool, arguments, Decision(consequential and not automatic, preview, digest)

    def check(self, user: UserContext, call: ToolCall, *, tainted: bool) -> Decision:
        return self._authorize(user, call, tainted)[2]

    async def run(
        self,
        user: UserContext,
        call: ToolCall,
        *,
        tainted: bool,
        approved_digest: str | None = None,
        step_id: str = "",
    ) -> str:
        """The host binds consent to a pending task step. Recheck its preview here."""
        tool, arguments, decision = self._authorize(user, call, tainted)
        if decision.needs_approval and approved_digest != decision.digest:
            raise ActionError("approval_required")
        deadline = asyncio.get_running_loop().time() + tool.timeout
        try:
            async with asyncio.timeout_at(deadline):
                result = await tool.invoke(user, arguments, step_id)
            current = asyncio.current_task()
            if current and current.cancelling():
                raise asyncio.CancelledError
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
        except TimeoutError:
            raise ActionError("tool_timeout") from None
        except ActionError as exc:
            # Only these fixed, actionable codes may reach the next model round.
            if exc.code in ("division_by_zero", "invalid_arguments", "note_unavailable"):
                raise ActionError(exc.code) from None
            raise ActionError("tool_failed") from None
        except Exception:  # noqa: BLE001 - never expose adapter errors to callers
            raise ActionError("tool_failed") from None
        try:
            valid = (
                type(result) is str and 0 < len(result) <= 8192 and tool.verify(arguments, result)
            )
        except Exception:  # noqa: BLE001 - third-party verifiers must fail closed
            valid = False
        if valid is not True:
            raise ActionError("verification_failed")
        return result


async def _add(user: UserContext, args: Arguments, step_id: str) -> str:
    return str(int(args["a"]) + int(args["b"]))


def addition_tool() -> Tool:
    return Tool(
        "add",
        "Add two integers.",
        {"a": int, "b": int},
        _add,
        lambda args, result: result == str(sum(int(args[k]) for k in ("a", "b"))),
    )


def demo_gateway(users: tuple[str, ...]) -> ActionGateway:
    return ActionGateway([addition_tool()], {uid: [Grant("add")] for uid in users})
