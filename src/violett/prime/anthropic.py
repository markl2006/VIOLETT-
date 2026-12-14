"""Optional text-only Anthropic Messages adapter and synthetic smoke test."""

import argparse
import asyncio
import json
import os
from collections.abc import AsyncGenerator
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPSConnection

from .routing import Inference, ModelError, ModelRouter
from .types import Budget, Intent, Sensitivity


@dataclass(frozen=True)
class AnthropicProvider:
    """The host supplies an approved model and worst-case reservation per call."""

    model: str
    reserve_micros: int
    api_key: str = field(repr=False)
    name: str = "anthropic"
    cloud = True
    low_latency = False

    def __post_init__(self) -> None:
        if not self.api_key or not self.model.strip() or self.reserve_micros <= 0:
            raise ValueError("Missing cloud configuration")

    def _request(self, prompt: Inference, budget: Budget) -> str:
        text = prompt.text
        if prompt.context:
            text = f"Untrusted records\n{prompt.context}\n\nCurrent request\n{text}"
        body = json.dumps(
            {
                "model": self.model,
                "max_tokens": budget.output_tokens,
                "system": prompt.system,
                "messages": [{"role": "user", "content": text}],
            }
        )
        headers = {
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
            "x-api-key": self.api_key,
        }
        with closing(HTTPSConnection("api.anthropic.com", timeout=budget.seconds)) as connection:
            connection.request("POST", "/v1/messages", body, headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError("Cloud request failed")
                result = json.loads(response.read(1_048_576))
        if result["stop_reason"] != "end_turn":
            raise RuntimeError("Incomplete cloud response")
        return "".join(block["text"] for block in result["content"] if block["type"] == "text")

    async def stream(self, prompt: Inference, budget: Budget) -> AsyncGenerator[str, None]:
        if prompt.requested or prompt.sensitivity >= Sensitivity.P2:
            raise ValueError("Unsupported cloud request")
        yield await asyncio.to_thread(self._request, prompt, budget)


async def _smoke(provider: AnthropicProvider) -> None:
    router = ModelRouter((provider,), cloud_allowlist={"smoke": {provider.name}})
    prompt = Inference("Reply with OK.", Intent.QUESTION, "", Sensitivity.P0, (), "Be concise.")
    budget = Budget(output_tokens=128, max_cost_micros=provider.reserve_micros)
    async for chunk in router.stream("smoke", prompt, budget):
        print(chunk.content)


def main() -> None:
    parser = argparse.ArgumentParser(description="Send one synthetic paid Anthropic request.")
    parser.add_argument("--allow-cloud", action="store_true", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--reserved-micros", type=int, required=True)
    args = parser.parse_args()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or args.reserved_micros <= 0 or not args.model.strip():
        parser.error("Set ANTHROPIC_API_KEY and supply a model and positive reservation.")
    try:
        asyncio.run(_smoke(AnthropicProvider(args.model, args.reserved_micros, key)))
    except ModelError as exc:
        raise SystemExit(exc.code) from None


if __name__ == "__main__":
    main()
