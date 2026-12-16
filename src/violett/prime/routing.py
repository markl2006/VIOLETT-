"""Provider selection and bounded inference, independent of tools and transport."""

import asyncio
import json
from collections.abc import AsyncGenerator, Collection, Mapping, Sequence
from contextlib import aclosing
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Protocol

from .types import Budget, Finish, Intent, Message, Sensitivity, ToolCall


@dataclass(frozen=True)
class Inference:
    text: str
    intent: Intent
    context: str
    sensitivity: Sensitivity
    tools: tuple[str, ...]
    system: str
    requested: ToolCall | None = None
    low_latency: bool = True
    messages: tuple[Message, ...] = ()
    definitions: tuple[dict[str, object], ...] = ()
    pinned: str = ""
    think: bool = False


@dataclass(frozen=True)
class Chunk:
    provider: str
    content: str | ToolCall | Finish
    cost_micros: int  # Cumulative reservation, including failed attempts.
    supports_tools: bool = False


class ModelError(Exception):
    def __init__(self, code: str, cost_micros: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.cost_micros = cost_micros


class Provider(Protocol):
    """Trusted adapters must honor the supplied limits and close on cancellation."""

    @property
    def name(self) -> str: ...

    @property
    def cloud(self) -> bool: ...

    @property
    def low_latency(self) -> bool: ...

    @property
    def reserve_micros(self) -> int: ...

    def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]: ...


def output_size(item: str | ToolCall) -> int:
    if isinstance(item, ToolCall):
        item = json.dumps([item.name, item.arguments], ensure_ascii=False)
    return len(item.encode("utf-8"))


def message_size(message: Message) -> int:
    size = 32 + output_size(message.content) + output_size(message.tool_name)
    return size + sum(48 + output_size(call) for call in message.calls)


def input_size(prompt: Inference) -> int:
    """Charge one token per UTF-8 byte plus framing before sending any input."""
    if prompt.messages:
        # Include the chat template allowance and serialized schemas only once.
        size = 64 + len(json.dumps(prompt.definitions, ensure_ascii=False).encode())
        return size + sum(map(message_size, prompt.messages))
    size = 64 + output_size(prompt.system) + output_size(prompt.text) + output_size(prompt.context)
    size += output_size(json.dumps(prompt.tools, ensure_ascii=False))
    return size + (output_size(prompt.requested) if prompt.requested else 0)


class ModelRouter:
    def __init__(
        self,
        providers: Sequence[Provider],
        *,
        cloud_allowlist: Mapping[str, Collection[str]] | None = None,
        preferred: Mapping[Intent, str] | None = None,
    ) -> None:
        self._providers = tuple(providers)
        self._cloud = {uid: frozenset(names) for uid, names in (cloud_allowlist or {}).items()}
        self._preferred = dict(preferred or {})
        if len({p.name for p in self._providers}) != len(self._providers):
            raise ValueError("Duplicate provider")
        for provider in self._providers:
            if type(provider.reserve_micros) is not int or provider.reserve_micros < 0:
                raise ValueError("Invalid provider reservation")

    def local_models(self) -> tuple[tuple[str, str, int | None], ...]:
        return tuple(
            (p.name, getattr(p, "model", ""), getattr(p, "context", None))
            for p in self._providers
            if not p.cloud
        )

    def fit(self, budget: Budget) -> Budget:
        """Reserve generation space before packing context for a single local model."""
        if len(self._providers) == 1:
            window = getattr(self._providers[0], "context", None)
            if type(window) is int and window > budget.output_tokens:
                return replace(
                    budget, context_tokens=min(budget.context_tokens, window - budget.output_tokens)
                )
        return budget

    def _candidates(self, uid: str, prompt: Inference) -> list[Provider]:
        allowed = (
            self._cloud.get(uid, ())
            if prompt.sensitivity in (Sensitivity.P0, Sensitivity.P1)
            else ()
        )
        preferred = self._preferred.get(prompt.intent)
        return sorted(
            (
                p
                for p in self._providers
                if (not p.cloud or p.name in allowed)
                and (not prompt.pinned or p.name == prompt.pinned)
            ),
            key=lambda p: (p.name != preferred, prompt.low_latency and not p.low_latency),
        )

    async def stream(
        self, uid: str, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[Chunk, None]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + budget.seconds
        if input_size(prompt) > budget.context_tokens:
            raise ModelError("context_limit")

        reserved = 0
        failure = "provider_unavailable"
        for provider in self._candidates(uid, prompt):
            if reserved + provider.reserve_micros > budget.max_cost_micros:
                failure = "cost_limit"
                continue
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise ModelError("provider_timeout", reserved)
            limits = replace(budget, seconds=remaining, max_cost_micros=provider.reserve_micros)
            reserved += provider.reserve_micros
            # Nested argument dictionaries must never alias the host's saved plan or history.
            capable = getattr(provider, "supports_tools", False) is True
            attempt = deepcopy(prompt)
            if not capable:
                attempt = replace(attempt, definitions=())
            used = 0
            finished = False
            failure = "provider_failed"
            end = object()
            try:
                async with aclosing(provider.stream(attempt, limits)) as stream:
                    while True:
                        # Never leave a timeout armed while the caller holds a chunk.
                        if loop.time() >= deadline:
                            raise TimeoutError
                        async with asyncio.timeout_at(deadline):
                            item = await anext(stream, end)
                        if loop.time() >= deadline:
                            raise TimeoutError
                        if item is end:
                            break
                        if finished:
                            raise ModelError("provider_protocol")
                        if isinstance(item, Finish):
                            if item.reason != "stop":
                                raise ModelError("incomplete_response")
                            for count, limit, code in (
                                (item.input_tokens, budget.context_tokens, "context_limit"),
                                (item.output_tokens, budget.output_tokens, "output_limit"),
                            ):
                                if count is not None:
                                    if type(count) is not int or count < 0:
                                        raise ModelError("provider_protocol")
                                    if count > limit:
                                        raise ModelError(code)
                            finished = True
                            yield Chunk(provider.name, item, reserved, capable)
                            continue
                        if not isinstance(item, (str, ToolCall)):
                            raise TypeError
                        if not item:
                            continue
                        used += output_size(item)
                        if used > budget.output_tokens:
                            break
                        yield Chunk(provider.name, item, reserved, capable)
            except ModelError as exc:
                raise ModelError(exc.code, reserved) from None
            except TimeoutError:
                failure = "provider_timeout"
                if used or loop.time() >= deadline:
                    raise ModelError(failure, reserved) from None
            except Exception:  # noqa: BLE001 - adapters can raise arbitrary SDK exceptions.
                # Never mix two providers' answers or surface raw provider errors.
                if used:
                    raise ModelError(failure, reserved) from None
            if used > budget.output_tokens:
                raise ModelError("output_limit", reserved)
            if (finished and not used) or (capable and used and not finished):
                raise ModelError("incomplete_response", reserved)
            if used:
                return
        raise ModelError(failure, reserved)


@dataclass(frozen=True)
class MockProvider:
    """A deterministic test double. Only explicit structured requests become calls."""

    name: str = "mock"
    cloud = False
    low_latency = True
    reserve_micros = 0

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall, None]:
        if prompt.requested:
            yield prompt.requested
            return
        for line in prompt.context.split("\n"):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(record, dict)
                and record.get("kind")
                and isinstance(record.get("text"), str)
            ):
                yield (
                    "Your notes say "
                    if record.get("status") == "confirmed"
                    else "Your notes suggest "
                )
                text = record["text"]
                _, separator, body = text.partition("\n")
                yield body.strip() if text.startswith("# ") and separator and body.strip() else text
                return
        yield "Mock reply to "
        yield prompt.text
