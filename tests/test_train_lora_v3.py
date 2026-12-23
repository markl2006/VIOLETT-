"""Offline trainer contract. No Torch, model weights, downloads or Ollama service."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

import train_lora_v3 as training
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity

ROOT = Path(__file__).resolve().parents[1]
ROW = {"id": "example", "task": "Compute two plus two.", "expected": "4"}
PROMPT = "<|im_start|>user\nCompute two plus two.<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"


class Tokenizer:
    eos_token_id = training.MARKERS["<|im_end|>"]

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert messages == [{"role": "user", "content": ROW["task"]}]
        assert not tokenize and add_generation_prompt and enable_thinking is False
        return PROMPT

    def encode(self, text, *, add_special_tokens):
        assert add_special_tokens is False
        if text in training.MARKERS:
            return [training.MARKERS[text]]
        if text == PROMPT:
            return [1, 2, 3]
        if text == "4":
            return [4]
        assert text == PROMPT + "4<|im_end|>"
        return [1, 2, 3, 4, self.eos_token_id]

    def convert_ids_to_tokens(self, index):
        return {self.eos_token_id: "<|im_end|>"}.get(index, str(index))


def test_training_sources_do_not_open_heldout(monkeypatch):
    reads = []
    original = Path.read_text

    def track(path, *args, **kwargs):
        reads.append(path.parent.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    rows = training.read_examples(ROOT)
    assert reads == ["fixtures_train_v2"] * 30 + ["fixtures_train"] * 10 + ["fixtures"] * 10
    assert len({row["task"] for row in rows}) == 50
    assert not any(row["id"].startswith("heldout-") for row in rows)


def test_training_probe_matches_real_provider_payload():
    chats = []

    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(
                200,
                json={
                    "model_info": {
                        "general.architecture": "qwen35",
                        "qwen35.context_length": 32768,
                    },
                    "capabilities": ["completion", "thinking"],
                    "thinking": {"values": [True, False], "default": True},
                },
            )
        assert request.url.path == "/api/chat"
        chats.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "4"},
                "done": True,
                "done_reason": "stop",
            },
        )

    provider = OllamaProvider(
        training.HOST, training.BASE_TAG, deterministic=True, transport=httpx.MockTransport(handle)
    )

    async def legacy_chat():
        prompt = Inference(
            ROW["task"],
            Intent.QUESTION,
            "",
            Sensitivity.P2,
            (),
            "",
            messages=(Message("user", ROW["task"]),),
            think=False,
        )
        budget = Budget(context_tokens=6144, output_tokens=2048, seconds=120)
        return [part async for part in provider.stream(prompt, budget)]

    assert asyncio.run(legacy_chat()) == ["4", Finish("stop")]
    assert chats == [training.chat_body(training.BASE_TAG, ROW["task"])]


@pytest.mark.parametrize("rendered", [PROMPT, None, PROMPT.split("<think>")[0]])
def test_installed_renderer_must_match_before_training(rendered):
    tokens = [str(i) for i in range(5)] + [""] * 248070
    for marker, index in training.MARKERS.items():
        tokens[index] = marker
    unloaded = []

    def handle(request):
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        body = json.loads(request.content)
        if request.url.path == "/api/show":
            assert body["verbose"] is True
            return httpx.Response(
                200,
                json={
                    "details": {"quantization_level": "Q4_K_M"},
                    "model_info": {
                        "tokenizer.ggml.tokens": tokens,
                        "tokenizer.ggml.eos_token_id": 248046,
                    },
                },
            )
        if request.url.path == "/api/generate":
            assert body["keep_alive"] == 0
            unloaded.append(body["model"])
            return httpx.Response(200, json={"done": True})
        assert request.url.path == "/api/chat" and body["_debug_render_only"] is True
        assert body["think"] is False
        response = {"model": body["model"]}
        if rendered is not None:
            response["_debug_info"] = {"rendered_template": rendered}
        return httpx.Response(200, json=response)

    with httpx.Client(base_url=training.HOST, transport=httpx.MockTransport(handle)) as client:
        args = (client, training.BASE_TAG, Tokenizer(), [ROW])
        if rendered == PROMPT:
            examples, _ = training.verify_prompts(*args)
            assert examples == [
                {"input_ids": [1, 2, 3, 4, 248046], "labels": [-100, -100, -100, 4, 248046]}
            ]
        else:
            with pytest.raises(RuntimeError, match="render-only"):
                training.verify_prompts(*args)
    assert unloaded == [training.BASE_TAG]


def test_template_without_empty_think_block_rejected(monkeypatch):
    tok = Tokenizer()
    monkeypatch.setattr(tok, "apply_chat_template", lambda *a, **kw: PROMPT.split("<think>")[0])
    with pytest.raises(RuntimeError, match="template"):
        training.encode_example(tok, ROW)


def test_export_preserves_multiline_template_projector_and_parameters():
    source = (
        "# FROM qwen3.5:9b\nFROM C:/models/base\nFROM C:/models/projector\n"
        'TEMPLATE """{{ .Prompt }}\n{{ .Response }}"""\n'
        "RENDERER qwen3.5\nPARSER qwen3.5\nPARAMETER temperature 1\nPARAMETER top_p 0.95\n"
    )
    generated = training.modelfile(source)
    assert generated == source.replace("C:/models/base", "./" + training.GGUF)
    base = {"modelfile": source, "template": "same", "renderer": "qwen3.5", "parser": "qwen3.5"}
    candidate = {**base, "modelfile": generated}
    training.verify_import(base, candidate)
    for override in (
        {"template": "different"},
        {"renderer": ""},
        {"parser": ""},
        {"modelfile": generated.replace("temperature 1", "temperature 0")},
    ):
        with pytest.raises(RuntimeError):
            training.verify_import(base, {**candidate, **override})
