"""Local v11 trainer contracts with a synthetic tokenizer and render-only Ollama."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

import train_lora_v3 as pipeline
from benchmarks.phase_1_adapter import train_lora_v11 as v11
from scripts import train_adapter

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "benchmarks/phase_1_adapter/fixtures_train_v7.thinking.json"


@pytest.mark.parametrize("family", v11.FAMILIES)
def test_single_family_gold_training(monkeypatch, family):
    gold = json.loads(SIDECAR.read_text(encoding="utf-8"))
    original = Path.read_text

    def training_only(path, *args, **kwargs):
        assert path == SIDECAR or path.parent == SIDECAR.parent / "fixtures_train_v7"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", training_only)
    rows = v11.read_examples(ROOT, family)
    assert len(rows) == len({row["task"] for row in rows}) == 150
    for row in rows:
        assert row["family"] == family
        assert row["id"].startswith(f"train-v7-{family}-")
        assert row["thinking"] == gold[row["id"]]
        assert row["answer"] == row["expected"]
        assert row["thinking"].endswith(row["answer"])
    epochs = list(v11.balanced_batches(rows, v11.EPOCHS))
    assert len(epochs) == 3
    assert epochs == list(v11.balanced_batches(rows, v11.EPOCHS))
    assert epochs[0] != epochs[1]
    for batches in epochs:
        assert sorted(batches) == [(i,) for i in range(150)]


def test_mismatched_gold_refused_before_parity(monkeypatch):
    original = Path.read_text
    gold = json.loads(original(SIDECAR, encoding="utf-8"))

    def stale(path, *args, **kwargs):
        return json.dumps(gold) if path == SIDECAR else original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", stale)
    key = next(iter(gold))
    gold[key] = ""
    with pytest.raises(RuntimeError, match="mismatched gold"):
        v11.read_examples(ROOT, "planning")
    del gold[key]
    with pytest.raises(RuntimeError, match="sidecar IDs"):
        v11.read_examples(ROOT, "planning")


def test_flat_copy_needs_only_adjacent_v3_and_v4(tmp_path):
    shutil.copy(v11.__file__, tmp_path)
    for version in (3, 4):
        shutil.copy(ROOT / f"train_lora_v{version}.py", tmp_path)
    command = [sys.executable, "-E", "-S"]
    help_text = subprocess.check_output(
        [*command, "train_lora_v11.py", "--help"], cwd=tmp_path, text=True
    )
    assert "--family" in help_text
    subprocess.run(
        [
            *command,
            "-c",
            (
                "import pathlib, sys, train_lora_v11 as v\n"
                "assert len(v.read_examples(pathlib.Path(sys.argv[1]), 'tools')) == 150"
            ),
            str(ROOT),
        ],
        cwd=tmp_path,
        check=True,
    )


def test_v11_cli_uses_gold_without_a_teacher(monkeypatch):
    run = Mock()
    monkeypatch.setattr(pipeline, "run", run)
    monkeypatch.setattr(pipeline, "api", Mock(side_effect=AssertionError("Unexpected model call")))
    with pytest.raises(SystemExit, match="2"):
        train_adapter.main(["--version", "11", "--check-only"])
    train_adapter.main(["--version", "11", "--family", "tools", "--check-only"])
    options = run.call_args.kwargs
    assert options["think"] and options.get("teacher_digest") is None
    assert len(options["load_rows"](ROOT)) == options["expected_prompts"] == 150
    assert options["schedule"] is v11.balanced_batches
    assert (options["epochs"], options["learning_rate"]) == (3, 5e-5)
    assert options["target"] == "violett-adapter-v11-tools:latest"
    assert options["gguf"] == "violett-adapter-v11-tools-Q4_K_M.gguf"
    assert options["output_dir"] == "adapter-out-v11-tools"


class Tokenizer:
    eos_token_id = pipeline.MARKERS["<|im_end|>"]

    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and add_generation_prompt and enable_thinking
        assert len(messages) == 1 and messages[0]["role"] == "user"
        task = messages[0]["content"]
        return f"<|im_start|>user\n{task}<|im_end|>\n<|im_start|>assistant\n<think>\n"

    def encode(self, text, *, add_special_tokens=False):
        assert not add_special_tokens
        ids = []
        for piece in re.split(r"(<\|im_start\|>|<\|im_end\|>|</?think>)", text):
            if piece in pipeline.MARKERS:
                ids.append(pipeline.MARKERS[piece])
            else:
                ids.extend(piece.encode("utf-8"))
        return ids

    def convert_ids_to_tokens(self, index):
        return {v: k for k, v in pipeline.MARKERS.items()}.get(index, str(index))


@pytest.mark.parametrize("extra_suffix", ["", "\n</think>\n\n"])
def test_gold_completion_mask_and_render_only_probe(monkeypatch, capsys, extra_suffix):
    tok = Tokenizer()
    vocab = [str(i) for i in range(256)] + [""] * 248000
    for marker, index in pipeline.MARKERS.items():
        vocab[index] = marker
    probes = []

    def api(client, path, **body):
        if path == "/api/ps":
            return {"models": []}
        assert body["model"] == pipeline.BASE_TAG
        if path == "/api/show":
            return {
                "details": {"quantization_level": "Q4_K_M"},
                "model_info": {
                    "tokenizer.ggml.tokens": vocab,
                    "tokenizer.ggml.eos_token_id": tok.eos_token_id,
                },
            }
        if path == "/api/generate":
            assert body["keep_alive"] == 0 and "prompt" not in body
            return {"done": True}
        assert path == "/api/chat" and body["_debug_render_only"] is True
        assert body["think"] is True
        assert body["options"]["num_ctx"] == 65536
        assert body["options"]["num_predict"] == 49152
        task = body["messages"][0]["content"]
        probes.append(task)
        prompt = f"<|im_start|>user\n{task}<|im_end|>\n<|im_start|>assistant\n<think>\n"
        return {
            "model": pipeline.BASE_TAG,
            "_debug_info": {"rendered_template": prompt + extra_suffix},
        }

    transformers = Mock()
    transformers.AutoTokenizer.from_pretrained.return_value = tok
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setattr(pipeline, "api", api)
    monkeypatch.setattr(pipeline, "train", Mock(side_effect=AssertionError("Unexpected training")))
    command = ["--version", "11", "--family", "planning", "--check-only"]
    if extra_suffix:
        with pytest.raises(RuntimeError, match="render-only"):
            train_adapter.main(command)
        assert len(probes) == 1
        return
    train_adapter.main(command)
    rows = v11.read_examples(ROOT, "planning")
    assert probes == [row["task"] for row in rows]
    assert "150 prompts matched" in capsys.readouterr().out
    row = rows[0]
    prompt, encoded = pipeline.encode_example(tok, row, think=True)
    completion = f"{row['thinking']}\n</think>\n\n{row['expected']}<|im_end|>"
    assert prompt.endswith("<|im_start|>assistant\n<think>\n")
    assert encoded["input_ids"] == tok.encode(prompt + completion)
    assert encoded["labels"] == [-100] * len(tok.encode(prompt)) + tok.encode(completion)
