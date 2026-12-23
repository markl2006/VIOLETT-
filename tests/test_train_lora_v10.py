"""Offline tests for family selection, private teacher caches and v10 chat parity."""

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

import train_lora_v3 as pipeline
from benchmarks.phase_1_adapter import evaluate as adapter
from benchmarks.phase_1_adapter import train_lora_v10 as v10
from scripts import train_adapter
from violett.prime.ollama import OllamaProvider

ROOT = Path(__file__).resolve().parents[1]
DIGEST = "a" * 64
TASK = "Compute two plus two."
PROMPT = f"<|im_start|>user\n{TASK}<|im_end|>\n<|im_start|>assistant\n<think>\n"
THINKING = "Private synthetic trace"
ROW = {"id": "test", "task": TASK, "expected": "4", "answer": "4", "thinking": THINKING}
OPTIONS = {
    "num_ctx": 32768,
    "num_predict": 24576,
    "temperature": 0,
    "seed": 42,
    "top_p": 1,
    "top_k": 1,
}


def test_thinking_probe_matches_real_provider_payload():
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
                    "thinking": {"values": [True, False], "default": False},
                },
            )
        assert request.url.path == "/api/chat"
        chats.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "thinking": THINKING, "content": "4"},
                "done": True,
                "done_reason": "stop",
                "eval_count": 5000,
            },
        )

    provider = OllamaProvider(
        pipeline.HOST,
        pipeline.BASE_TAG,
        context=32768,
        allow_thinking=True,
        deterministic=True,
        transport=httpx.MockTransport(handle),
    )
    assert asyncio.run(adapter._answer(provider, TASK)) == "4"
    assert chats == [v10.chat_body(pipeline.BASE_TAG, TASK)]


def test_flat_copy_and_family_flag(tmp_path):
    shutil.copy(v10.__file__, tmp_path)
    for name in ("train_lora_v3.py", "train_lora_v4.py"):
        shutil.copy(ROOT / name, tmp_path)
    command = [sys.executable, "-E", "-S", "train_lora_v10.py"]
    result = subprocess.run(
        [*command, "--help"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert "--family" in result.stdout
    for args in ([], ["--family", "base"]):
        with pytest.raises(SystemExit, match="2"):
            train_adapter.main(["--version", "10", "--check-only", *args])


@pytest.mark.parametrize("family", v10.FAMILIES)
def test_single_family_schedule(monkeypatch, family):
    reads = set()
    original = Path.read_text

    def track(path, *args, **kwargs):
        reads.add(path.parent.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    rows = v10.read_examples(ROOT, family)
    assert reads == {"fixtures_train", *(f"fixtures_train_v{v}" for v in range(2, 6))}
    assert len(rows) == 36 and all(r["family"] == family for r in rows)
    kept = rows[::3]
    batches = list(v10.balanced_batches(kept, v10.EPOCHS))
    assert len(batches) == 2
    assert batches == list(v10.balanced_batches(kept, 2))
    for epoch in batches:
        assert sorted(group[0] for group in epoch) == list(range(len(kept)))


def test_collect_correct_only_and_replay_private_cache(tmp_path, monkeypatch, capsys):
    rows = v10.read_examples(ROOT, "planning")
    out = tmp_path / "runtime/adapter-out-v10-planning"
    teacher = {"name": pipeline.BASE_TAG, "digest": DIGEST, "context_length": 32768}
    seen = []
    resident = []

    def handle(request):
        body = json.loads(request.content or b"{}")
        path = request.url.path
        if path == "/api/ps":
            data = {"models": resident}
        elif path == "/api/tags":
            data = {"models": [teacher]}
        elif path == "/api/show":
            data = {
                "details": {"quantization_level": "Q4_K_M"},
                "model_info": {"general.architecture": "qwen35", "qwen35.context_length": 32768},
                "capabilities": ["thinking"],
            }
        elif path == "/api/generate":
            assert body["keep_alive"] == 0 and body["model"] == teacher["name"]
            resident.clear()
            data = {"done": True}
        else:
            assert path == "/api/chat"
            row = rows[len(seen)]
            assert body["model"] == teacher["name"] and body["think"] is True
            assert body["options"] == OPTIONS
            assert body["messages"] == [{"role": "user", "content": row["task"]}]
            resident[:] = [teacher]
            seen.append(row["task"])
            message = {"content": row["expected"], "thinking": THINKING}
            if len(seen) == 1:
                message["content"] = "incorrect"
            if len(seen) == 2:
                message["content"] += " "
            if len(seen) == 3:
                message["thinking"] = ""
            data = {
                "model": teacher["name"],
                "message": message,
                "done": True,
                "done_reason": "length" if len(seen) == 4 else "stop",
            }
        return httpx.Response(200, json=data)

    make_client = httpx.Client
    client = make_client(base_url=pipeline.HOST, transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(pipeline, "run", Mock())
    train_adapter.main(
        ["--version", "10", "--family", "planning", "--out", str(out), "--check-only"]
    )
    assert seen == [r["task"] for r in rows] and not resident
    log = capsys.readouterr().out
    assert "kept 32/36 thinking traces, skipped 4" in log and THINKING not in log
    cache = json.loads((out / "thinking-traces.json").read_text())
    kept = cache["traces"]
    assert kept == [{**r, "thinking": THINKING, "answer": r["expected"]} for r in rows[4:]]
    kwargs = pipeline.run.call_args.kwargs
    assert kwargs["load_rows"](ROOT) == kept
    assert kwargs["expected_prompts"] == 32
    assert kwargs["teacher_digest"] == DIGEST
    assert kwargs["target"] == "violett-adapter-v10-planning:latest"
    assert kwargs["gguf"] == "violett-adapter-v10-planning-Q4_K_M.gguf"
    assert kwargs["output_dir"] == "adapter-out-v10-planning"
    assert kwargs["learning_rate"] == 5e-5 and kwargs["epochs"] == 2

    with make_client(base_url=pipeline.HOST, transport=httpx.MockTransport(handle)) as replay:
        assert v10.distill(replay, rows, out, export_only=True) == (kept, DIGEST)
        assert len(seen) == 36
        teacher["digest"] = "b" * 64
        with pytest.raises(RuntimeError, match="changed"):
            v10.distill(replay, rows, out)
        teacher["digest"] = DIGEST
        with pytest.raises(RuntimeError, match="changed"):
            v10.distill(replay, v10.read_examples(ROOT, "memory"), out)
        cache["traces"][0]["answer"] = "wrong"
        (out / "thinking-traces.json").write_text(json.dumps(cache))
        with pytest.raises(RuntimeError, match="Invalid cached"):
            v10.distill(replay, rows, out)


class Tokenizer:
    eos_token_id = pipeline.MARKERS["<|im_end|>"]

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert messages == [{"role": "user", "content": TASK}]
        assert not tokenize and add_generation_prompt and enable_thinking
        return PROMPT

    def encode(self, text, *, add_special_tokens):
        assert add_special_tokens is False
        if text in pipeline.MARKERS:
            return [pipeline.MARKERS[text]]
        if text == PROMPT:
            return [1, 2]
        completion = f"{THINKING}\n</think>\n\n4"
        target = [3, pipeline.MARKERS["</think>"], 4]
        if text == completion:
            return target
        assert text == PROMPT + completion + "<|im_end|>"
        return [1, 2, *target, self.eos_token_id]

    def convert_ids_to_tokens(self, index):
        return {v: k for k, v in pipeline.MARKERS.items()}.get(index, str(index))


@pytest.mark.parametrize("rendered", [PROMPT, PROMPT + "\n</think>\n\n", None])
def test_thinking_parity_and_mask(monkeypatch, capsys, rendered):
    tok = Tokenizer()
    released = []
    tokens = [str(i) for i in range(5)] + [""] * 248070
    for marker, index in pipeline.MARKERS.items():
        tokens[index] = marker

    def api(client, path, **body):
        if path == "/api/ps":
            return {"models": []}
        if path == "/api/show":
            return {
                "details": {"quantization_level": "Q4_K_M"},
                "model_info": {
                    "tokenizer.ggml.tokens": tokens,
                    "tokenizer.ggml.eos_token_id": 248046,
                },
            }
        if path == "/api/generate":
            released.append(body["model"])
            return {"done": True}
        assert path == "/api/chat" and body["_debug_render_only"] is True
        assert body["think"] is True and body["options"] == OPTIONS
        assert body["messages"] == [{"role": "user", "content": TASK}]
        return {"model": body["model"], "_debug_info": {"rendered_template": rendered}}

    monkeypatch.setattr(pipeline, "api", api)
    if rendered == PROMPT:
        examples, _ = pipeline.verify_prompts(None, pipeline.BASE_TAG, tok, [ROW], think=True)
        assert examples == [
            {
                "input_ids": [1, 2, 3, 248069, 4, 248046],
                "labels": [-100, -100, 3, 248069, 4, 248046],
            }
        ]
        log = capsys.readouterr().out
        assert "1 prompts matched" in log and THINKING not in log
    else:
        with pytest.raises(RuntimeError, match="render-only"):
            pipeline.verify_prompts(None, pipeline.BASE_TAG, tok, [ROW], think=True)
    assert released == [pipeline.BASE_TAG]
