"""Local-only Ollama chat over cancellable HTTP. No model loading or tool execution."""

import asyncio
import json
import os
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any

import httpx

from .routing import Inference, ModelError, input_size, output_size
from .types import Budget, Finish, Message, ToolCall

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(
    rf"(?:http://127\.0\.0\.1|https://{_LABEL}\.{_LABEL}\.ts\.net)(?::([1-9][0-9]{{0,4}}))?/?"
)
_MODEL = re.compile(r"(?:[\w.-]+/)*[\w.-]+(?::[\w.-]+)?", re.ASCII)
_MAX_FRAME = 256 * 1024


def _message(message: Message) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.calls:
        wire["tool_calls"] = [
            {"function": {"index": i, "name": call.name, "arguments": call.arguments}}
            for i, call in enumerate(message.calls)
        ]
    if message.tool_name:
        wire["tool_name"] = message.tool_name
    return wire


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ModelError("provider_protocol")
    return result


def _decode(raw: bytes | bytearray) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ModelError("provider_protocol") from None
    if not isinstance(data, dict):
        raise ModelError("provider_protocol")
    if "error" in data:
        raise ModelError("provider_failed")
    if data.get("remote_host") or data.get("remote_model"):
        raise ModelError("remote_model")
    return data


async def _body(response: httpx.Response, limit: int) -> AsyncGenerator[bytes, None]:
    if response.status_code == 413:
        raise ModelError("context_limit")
    if response.status_code != 200:
        raise ModelError("provider_failed")
    if response.headers.get("content-encoding", "identity") != "identity":
        raise ModelError("provider_protocol")
    async for data in response.aiter_bytes():
        limit -= len(data)
        if limit < 0:
            raise ModelError("provider_protocol")
        yield data


async def _frames(response: httpx.Response) -> AsyncGenerator[dict[str, Any], None]:
    """JSON records can span transport chunks, including inside UTF-8 code points."""
    pending = bytearray()
    async for data in _body(response, 16 * 1024 * 1024):
        for i, part in enumerate(data.split(b"\n")):
            if i and pending:
                yield _decode(pending)
                pending.clear()
            pending.extend(part)
            if len(pending) > _MAX_FRAME:
                raise ModelError("provider_protocol")
    if pending:
        yield _decode(pending)


def _call(raw: Any, ordinal: int) -> ToolCall:
    if not isinstance(raw, dict) or raw.get("type", "function") != "function":
        raise ModelError("invalid_tool_call")
    function = raw.get("function")
    if not isinstance(function, dict):
        raise ModelError("invalid_tool_call")
    name, arguments = function.get("name"), function.get("arguments")
    index = function.get("index", ordinal)
    if (
        type(index) is not int
        or index != ordinal
        or not isinstance(name, str)
        or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,63}", name)
        or not isinstance(arguments, dict)
        or any(type(v) not in (str, int, bool) for v in arguments.values())
    ):
        raise ModelError("invalid_tool_call")
    return ToolCall(name, arguments)


def _metric(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    if value is not None and (type(value) is not int or value < 0):
        raise ModelError("provider_protocol")
    return value


def _finish(frame: dict[str, Any], budget: Budget, context: int) -> Finish:
    if frame.get("done_reason") == "length":
        raise ModelError("output_limit")
    if frame.get("done_reason") != "stop":
        raise ModelError("incomplete_response")
    inputs = _metric(frame, "prompt_eval_count")
    outputs = _metric(frame, "eval_count")
    if inputs is not None and inputs > min(budget.context_tokens, context - budget.output_tokens):
        raise ModelError("context_limit")
    if outputs is not None and outputs > budget.output_tokens:
        raise ModelError("output_limit")

    # Optional timings are observational only. Missing or malformed extras
    # cannot alter the generation's acceptance or budget.
    def duration(key: str) -> int | None:
        value = frame.get(key)
        return value if type(value) is int and 0 <= value < 2**53 else None

    return Finish(
        "stop",
        inputs,
        outputs,
        _metric(frame, "total_duration"),
        _metric(frame, "eval_duration"),
        load_ns=duration("load_duration"),
        prompt_eval_ns=duration("prompt_eval_duration"),
    )


def _visible(text: str) -> tuple[str, str]:
    """Keep possible prefixes until a split inline thinking tag can be ruled out."""
    if re.search(r"<\s*/?\s*(?:think|analysis)", text, re.IGNORECASE):
        raise ModelError("provider_protocol")
    start = text.rfind("<")
    if start >= 0:
        prefix = text[start + 1 :].lstrip().removeprefix("/").lstrip().lower()
        if any(tag.startswith(prefix) for tag in ("think", "analysis")):
            return text[:start], text[start:]
    return text, ""


def _parts(frame: dict[str, Any], model: str) -> tuple[str, list[Any]]:
    if frame.get("model", model) != model:
        raise ModelError("provider_protocol")
    if type(frame.get("done")) is not bool or (not frame["done"] and frame.get("done_reason")):
        raise ModelError("provider_protocol")
    message = frame.get("message")
    if not isinstance(message, dict) or message.get("role") != "assistant":
        raise ModelError("provider_protocol")
    text, proposals = message.get("content", ""), message.get("tool_calls", [])
    if not isinstance(text, str) or not isinstance(proposals, list):
        raise ModelError("provider_protocol")
    return text, proposals


@dataclass(frozen=True)
class ThinkingMode:
    """The explicit chat setting and the model's independently advertised controls."""

    enabled: bool
    capable: bool
    default: bool | None


@dataclass(frozen=True)
class OllamaProvider:
    url: str = field(repr=False)
    model: str
    token: str = field(default="", repr=False)
    context: int = 8192
    allow_thinking: bool = False
    deterministic: bool = field(default=False, kw_only=True)
    transport: httpx.AsyncBaseTransport | None = field(default=None, kw_only=True, repr=False)
    # Compare the existing /show response with a cold benchmark probe before decoding.
    verify_metadata: Callable[[dict[str, Any], ThinkingMode], None] | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    # Numeric evidence only, before a length/byte-limit rejection can discard Finish.
    # An observer is local to an individual evaluation attempt.
    observe_usage: Callable[[dict[str, int]], None] | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    name = "ollama"
    cloud = False
    low_latency = True
    reserve_micros = 0
    supports_tools = True

    def __post_init__(self) -> None:
        if type(self.allow_thinking) is not bool:
            raise ValueError("Expected a boolean thinking policy")
        if type(self.deterministic) is not bool:
            raise ValueError("Expected a boolean deterministic decoding policy")
        origin = _ORIGIN.fullmatch(self.url)
        if not origin or int(origin[1] or 1) > 65535:
            raise ValueError("Expected a loopback HTTP or authenticated tailnet HTTPS origin")
        if self.url.startswith("https:") and not self.token:
            raise ValueError("Missing gateway token")
        if self.token and not re.fullmatch(r"[!-~]+", self.token):
            raise ValueError("Invalid gateway token")
        # Validate the underlying tag even when the caller explicitly supplied :local.
        tag = self.model.removesuffix(":local")
        if not _MODEL.fullmatch(tag) or tag.lower().endswith((":cloud", "-cloud", ":local")):
            raise ValueError("Expected an installed local Ollama model")
        if type(self.context) is not int or self.context < 1:
            raise ValueError("Invalid context window")

    @classmethod
    def from_env(cls) -> "OllamaProvider":
        try:
            context = int(os.environ.get("VIOLETT_OLLAMA_CONTEXT", "8192"))
        except ValueError:
            raise ValueError("Invalid context window") from None
        return cls(
            url=os.environ.get("VIOLETT_OLLAMA_URL", ""),
            model=os.environ.get("VIOLETT_OLLAMA_MODEL", ""),
            token=os.environ.get("VIOLETT_OLLAMA_TOKEN", ""),
            context=context,
        )

    def thinking_mode(self, meta: dict[str, Any], *, requested: bool = False) -> ThinkingMode:
        """Resolve /api/show once for both the identity check and the outgoing think flag."""
        advertised = "thinking" in meta["capabilities"]
        # An explicitly enabled benchmark cannot silently revert to instant decoding.
        require_thinking = self.deterministic and self.allow_thinking and requested is True
        if require_thinking and not advertised:
            raise ModelError("unsupported_model")
        controls = meta.get("thinking")
        if controls is None:
            # Older servers can list a capability without declaring any default.
            return ThinkingMode(require_thinking, advertised, None)
        values = controls.get("values") if isinstance(controls, dict) else None
        # All other profiles still require the option to turn thinking off.
        if not isinstance(values, list) or not any(value is require_thinking for value in values):
            raise ModelError("unsupported_model")
        default = controls.get("default")
        capable = any(value is True for value in values)
        enabled = self.allow_thinking and requested is True and advertised and capable
        return ThinkingMode(enabled, capable, default if type(default) is bool else None)

    async def _preflight(self, client: httpx.AsyncClient, prompt: Inference) -> bool:
        # Recheck every round. A local alias can change between two requests.
        query = {"model": self.model, "options": {"num_ctx": self.context}}
        async with client.stream("POST", "/api/show", json=query) as response:
            raw = bytearray()
            async for data in _body(response, 4 * 1024 * 1024):
                raw.extend(data)
        meta = _decode(raw)
        caps, info = meta.get("capabilities"), meta.get("model_info")
        if (
            not isinstance(caps, list)
            or "completion" not in caps
            or (prompt.definitions and "tools" not in caps)
        ):
            raise ModelError("unsupported_model")
        if not isinstance(info, dict) or not info:
            raise ModelError("unsupported_model")
        architecture = info.get("general.architecture")
        for limit in (
            _metric(info, f"{architecture}.context_length"),
            _metric(meta, "serving_context_length"),
        ):
            if limit and self.context > limit:
                raise ModelError("context_limit")
        mode = self.thinking_mode(meta, requested=prompt.think)
        if self.verify_metadata is not None:
            self.verify_metadata(meta, mode)
        return mode.enabled

    async def _chat(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        size = input_size(prompt)
        if size > budget.context_tokens or size + budget.output_tokens > self.context:
            raise ModelError("context_limit")
        if not prompt.messages:
            raise ModelError("provider_protocol")
        headers = {"Accept-Encoding": "identity"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        options = {"num_ctx": self.context, "num_predict": budget.output_tokens}
        if self.deterministic:
            # Override sampling defaults embedded in the installed Modelfile.
            options.update(temperature=0, seed=42, top_p=1, top_k=1)
        body = {
            "model": self.model,
            "messages": [_message(message) for message in prompt.messages],
            "tools": prompt.definitions,
            "stream": True,
            "truncate": False,
            "shift": False,
            "options": options,
        }
        finish = None
        calls: list[ToolCall] = []
        held = ""
        used = 0
        async with httpx.AsyncClient(
            base_url=self.url,
            headers=headers,
            timeout=budget.seconds,
            trust_env=False,
            follow_redirects=False,
            transport=self.transport,
        ) as client:
            # Always send the verified choice. Omitting it selects the model default.
            body["think"] = await self._preflight(client, prompt)
            async with client.stream("POST", "/api/chat", json=body) as response:
                async for frame in _frames(response):
                    if finish:
                        raise ModelError("provider_protocol")
                    content, proposals = _parts(frame, self.model)
                    if (
                        self.deterministic
                        and not body["think"]
                        and frame["message"].get("thinking")
                    ):
                        raise ModelError("unexpected_thinking")
                    if frame["done"] and self.observe_usage is not None:
                        self.observe_usage(
                            {
                                key: frame[key]
                                for key in (
                                    "prompt_eval_count",
                                    "eval_count",
                                    "total_duration",
                                    "eval_duration",
                                    "prompt_eval_duration",
                                    "load_duration",
                                )
                                if type(frame.get(key)) is int and 0 <= frame[key] < 2**53
                            }
                        )
                    used += output_size(content)
                    for proposal in proposals:
                        if len(calls) >= budget.max_steps:
                            raise ModelError("step_limit")
                        call = _call(proposal, len(calls))
                        used += output_size(call)
                        calls.append(call)
                    if used > budget.output_tokens:
                        raise ModelError("output_limit")
                    if frame["done"]:
                        finish = _finish(frame, budget, self.context)
                        # Hidden tokens consume the same budget, but never enter chat history.
                        if body["think"] and not finish.output_tokens:
                            raise ModelError("missing_usage")
                    visible, held = _visible(held + content)
                    if visible:
                        yield visible

        # Even a well-formed call is provisional until the complete stream succeeds.
        if not finish or not used:
            raise ModelError("incomplete_response")
        if held:
            yield held
        for call in calls:
            yield call
        yield finish

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + budget.seconds
        try:
            async with aclosing(self._chat(prompt, budget)) as stream:
                while True:
                    if loop.time() >= deadline:
                        raise TimeoutError
                    async with asyncio.timeout_at(deadline):
                        item = await anext(stream, None)
                    if loop.time() >= deadline:
                        raise TimeoutError
                    if item is None:
                        return
                    yield item
        except (TimeoutError, httpx.TimeoutException):
            raise ModelError("provider_timeout") from None
        except httpx.HTTPError:
            raise ModelError("provider_disconnected") from None
        except UnicodeError:
            raise ModelError("provider_protocol") from None
