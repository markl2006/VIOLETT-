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
    inputs: Mapping[str, type[str] | type[int] | type[bool]]
    invoke: Handler
    verify: Verifier
    operation: Operation = Operation.OBSERVE
    scopes: frozenset[str] = frozenset()
    reversible: bool = False
    outbound: bool = False
    side_effects: str = "none"
    timeout: float = 3.0

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.operation, Operation):
            raise ValueError("Invalid tool manifest")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("Invalid tool timeout")
        if self.inputs.keys() & {"uid", "user_id", "session_id"}:
            raise ValueError("Identity is supplied by the host")
        if any(t not in (str, int, bool) for t in self.inputs.values()):
            raise ValueError("Unsupported input schema")
        object.__setattr__(self, "inputs", MappingProxyType(dict(self.inputs)))
        object.__setattr__(self, "scopes", frozenset(self.scopes))

    def validate(self, arguments: Arguments) -> Arguments:
        if not isinstance(arguments, Mapping):
            raise ActionError("invalid_arguments")
        snapshot = dict(arguments)
        if snapshot.keys() != self.inputs.keys():
            raise ActionError("invalid_arguments")
        for name, value in snapshot.items():
            # bool is an int subclass. A schema must distinguish true from 1.
            if type(value) is not self.inputs[name]:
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

    def _authorize(
        self, user: UserContext, call: ToolCall, tainted: bool
    ) -> tuple[Tool, Arguments, Decision]:
        if type(call.name) is not str:
            raise ActionError("not_allowed")
        tool = self._tools.get(call.name)
        if tool is None or not (grant := self._grant(user, tool)):
            raise ActionError("not_allowed")
        arguments = tool.validate(call.arguments)
        consequential = tool.operation == Operation.EXECUTE or tool.outbound
        automatic = grant.automatic and tool.reversible and not tainted
        preview = json.dumps(
            {
                "tool": tool.name,
                "arguments": dict(arguments),
                "operation": tool.operation,
                "effects": tool.side_effects,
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
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
        except TimeoutError:
            raise ActionError("tool_timeout") from None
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


def demo_gateway(users: tuple[str, ...]) -> ActionGateway:
    add = Tool(
        "add",
        "Add two integers.",
        {"a": int, "b": int},
        _add,
        lambda args, result: result == str(sum(int(args[k]) for k in ("a", "b"))),
    )
    return ActionGateway([add], {uid: [Grant("add")] for uid in users})
