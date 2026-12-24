"""Exercise deterministic thinking with a local synthetic Ollama transport."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from benchmarks import lab_trace
from benchmarks.diagnostics import model_details, monitor
from violett.prime.gate import score
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity

MODEL = "qwen3.5:9b"
DIGEST = "b" * 64
INFO = {
    "capabilities": ["completion", "tools", "thinking"],
    "model_info": {"general.architecture": "qwen35", "qwen35.context_length": 65536},
    "details": {"quantization_level": "Q4_K_M"},
    "template": "fixture template",
}
BUDGET = Budget(context_tokens=16384, output_tokens=49152)
PROMPT = Inference(
    "Add two and two.",
    Intent.QUESTION,
    "",
    Sensitivity.P2,
    (),
    "",
    messages=(Message("user", "Add two and two."),),
    think=True,
)


def provider(handle):
    return OllamaProvider(
        "http://127.0.0.1:11434",
        MODEL,
        context=65536,
        allow_thinking=True,
        deterministic=True,
        transport=httpx.MockTransport(handle),
    )


async def generate(active):
    return [part async for part in active.stream(PROMPT, BUDGET)]


@pytest.mark.parametrize("controls", [None, {"values": [True, False], "default": False}])
def test_cold_identity_matches_thinking_chat_and_only_content_is_scored(controls):
    info = INFO if controls is None else {**INFO, "thinking": controls}
    checks, events, chats = {}, [], []
    tag = {"name": MODEL, "digest": DIGEST}

    def handle(request):
        path = request.url.path
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.22"})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [tag]})
        if path == "/api/ps":
            resident = {**tag, "size": 5 << 30, "size_vram": 5 << 30, "context_length": 65536}
            return httpx.Response(200, json={"models": [resident] if chats else []})
        body = json.loads(request.content)
        if path == "/api/show":
            assert body == {"model": MODEL, "options": {"num_ctx": 65536}}
            return httpx.Response(200, json=info)
        assert path == "/api/chat"
        chats.append(body)
        return httpx.Response(
            200,
            content=(
                b'{"message":{"role":"assistant","thinking":"PRIVATE"},"done":false}\n'
                b'{"message":{"role":"assistant","content":"4","thinking":"PRIVATE"},'
                b'"done":true,"done_reason":"stop","eval_count":9201}\n'
            ),
        )

    async def sample():
        return "NVIDIA GeForce RTX 5080, 570.65, 16303, 10551, 17"

    async def run():
        active = provider(handle)

        def verify_identity(metadata, mode):
            current = model_details(metadata, active, "Q4_K_M", mode=mode)
            assert {**current, "digest": DIGEST} == checks["model"]

        async with monitor(
            active,
            DIGEST,
            checks,
            live=True,
            sample=sample,
            quantization="Q4_K_M",
            exclusive=True,
            cold_start=True,
        ) as verify:
            output = await generate(replace(active, verify_metadata=verify_identity))
            assert (await verify())["after"]["context_length"] == 65536
            return output

    with lab_trace.capture(lambda kind, event: events.append((kind, event))):
        parts = asyncio.run(run())
    assert parts == ["4", Finish("stop", output_tokens=9201)]
    assert score(parts[0], "4") == 1
    assert "PRIVATE" not in repr((events, checks, parts))
    assert checks["model"]["thinking"] is checks["model"]["thinking_capable"] is True
    assert checks["model"]["thinking_default"] is (None if controls is None else False)
    assert len(chats) == 1
    assert chats[0]["think"] is True
    assert chats[0]["model"] == MODEL
    assert chats[0]["options"] == {
        "num_ctx": 65536,
        "num_predict": 49152,
        "temperature": 0,
        "seed": 42,
        "top_p": 1,
        "top_k": 1,
    }


@pytest.mark.parametrize(
    "override",
    [
        {"capabilities": ["completion", "tools"]},
        {"thinking": {"values": [False]}},
        {"thinking": {"values": [False, 1]}},
    ],
)
def test_required_thinking_cannot_silently_downgrade(override):
    info = {**INFO, **override}

    def handle(request):
        assert request.url.path == "/api/show"
        return httpx.Response(200, json=info)

    active = provider(handle)
    with pytest.raises(ModelError, match="unsupported_model"):
        model_details(info, active, "Q4_K_M")
    with pytest.raises(ModelError, match="unsupported_model"):
        asyncio.run(generate(active))


@pytest.mark.parametrize(
    "usage,code", [({}, "missing_usage"), ({"eval_count": 49153}, "output_limit")]
)
def test_hidden_tokens_are_still_charged(usage, code):
    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json=INFO)
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "thinking": "PRIVATE", "content": "4"},
                "done": True,
                "done_reason": "stop",
                **usage,
            },
        )

    with pytest.raises(ModelError, match=code):
        asyncio.run(generate(provider(handle)))
