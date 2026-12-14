"""Route Violett turns by task type, with optional Claude assistance."""

import os
import re
import json
import logging
import aiohttp
from typing import Dict, Any, List, AsyncGenerator, Tuple
from dotenv import load_dotenv

from violett.paths import PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env")

logger = logging.getLogger("violett.router")
logger.setLevel(logging.INFO)

# Anthropic Configuration
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

# Anthropic API model IDs.
MODEL_CLAUDE_SONNET = "claude-sonnet-5-5"
MODEL_CLAUDE_HAIKU = "claude-haiku-5-5"
MODEL_CLAUDE_OPUS = "claude-opus-5-5"


class ModelDecision:
    LOCAL_5080 = "local_rtx5080_llama"
    CLAUDE_HAIKU = "claude_haiku"
    CLAUDE_SONNET = "claude_sonnet"


_HARD_TASK = re.compile(
    r"\b(?:implement|debug|refactor|troubleshoot|derive|architect|prove|"
    r"write (?:me )?(?:some |a )?(?:code|script|program)|"
    r"design (?:a|the|an) .{0,35}\b(?:system|pipeline|architecture|experiment)|"
    r"root cause|production ready)\b"
)
_MEDIUM_TASK = re.compile(
    r"\b(?:compare|evaluate|analyze|analyse|summarize|synthesize|tradeoffs?|"
    r"pros and cons|give me a plan|plan out|review this)\b"
)
_FOLLOW_UP = re.compile(r"^(?:and )?(?:go deeper|expand on that|now do that|do the same|why|how so)[?.! ]*$")
_BASIC_DEFINITION = re.compile(r"^(?:what (?:is|are)|define)\s+[\w -]+[?!. ]*$")


def classify_complexity(user_prompt: str, history: List[Dict[str, str]] = None) -> Tuple[str, str]:
    """Estimate the work requested without using prompt length as difficulty."""
    text = " ".join((user_prompt or "").lower().split())
    if _FOLLOW_UP.fullmatch(text):
        previous = next((turn["content"] for turn in reversed(history or []) if turn["role"] == "user"), "")
        if previous:
            text = previous.lower()
    if _HARD_TASK.search(text):
        return ModelDecision.CLAUDE_SONNET, "Implementation or deep analysis"
    if _MEDIUM_TASK.search(text):
        return ModelDecision.CLAUDE_HAIKU, "Comparison, synthesis, or planning"
    if _BASIC_DEFINITION.fullmatch(text):
        return ModelDecision.LOCAL_5080, "Basic definition"
    return ModelDecision.LOCAL_5080, "Conversation or basic knowledge"


class DecisiveModelRouter:
    """Orchestrates multi-tier inference with instant fallback."""

    def __init__(self):
        self.api_key = ANTHROPIC_API_KEY

    def decide_tier(self, prompt: str, history: List[Dict[str, str]] = None) -> Tuple[str, str]:
        tier, reason = classify_complexity(prompt, history)
        if tier != ModelDecision.LOCAL_5080 and not self.api_key:
            return ModelDecision.LOCAL_5080, f"{reason}; Claude API key unavailable"
        return tier, reason

    async def stream_claude(
        self,
        model_id: str,
        messages: List[Dict[str, str]],
        system_prompt: str,
        max_tokens: int = 400,
    ) -> AsyncGenerator[str, None]:
        """Streams tokens from Anthropic Claude API using SSE."""
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is not set.")

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

        payload: Dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "stream": True,
            "system": system_prompt,
            "messages": messages,
        }

        timeout = aiohttp.ClientTimeout(total=90.0, sock_connect=5.0, sock_read=30.0)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(ANTHROPIC_URL, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    err_body = await resp.text()
                    logger.error(f"Claude API HTTP {resp.status}: {err_body[:200]}")
                    raise RuntimeError(f"Claude API HTTP {resp.status}")

                completed = False
                stop_reason = None
                async for line in resp.content:
                    if not line:
                        continue
                    decoded = line.decode("utf-8").strip()
                    if decoded.startswith("data: "):
                        data_str = decoded[6:]
                        if data_str == "[DONE]":
                            completed = True
                            break
                        try:
                            ev = json.loads(data_str)
                        except ValueError:
                            continue
                        ev_type = ev.get("type")
                        if ev_type == "error":
                            raise RuntimeError("Claude returned a streaming error")
                        if ev_type == "message_delta":
                            stop_reason = ev.get("delta", {}).get("stop_reason")
                        if ev_type == "message_stop":
                            completed = True
                            break
                        if ev_type == "content_block_delta":
                            delta = ev.get("delta", {})
                            if delta.get("type") == "text_delta" and delta.get("text"):
                                yield delta["text"]
                if not completed:
                    raise RuntimeError("Claude stream ended before completion")
                if stop_reason == "max_tokens":
                    raise RuntimeError("Claude reached the response limit")


# Global Singleton Router
router = DecisiveModelRouter()
