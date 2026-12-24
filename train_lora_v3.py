"""Train and export the Phase 1 Qwen3.5 adapter on an idle RTX 5080.

See docs/training-pipeline.md for the isolated PC environment. No training
dependencies are imported by Lab. Run --check-only to verify the installed baseline.
"""

import argparse
import gc
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from functools import partial
from hashlib import sha256
from pathlib import Path

BASE = "Qwen/Qwen3.5-9B"
REVISION = "c202236235762e1c871ad0ccb60c8ee5ba337b9a"
BASE_TAG = "qwen3.5:9b"
TARGET = "violett-adapter-3:latest"
HOST = "http://127.0.0.1:11434"
TRAIN_SETS = (("fixtures_train_v2", 30), ("fixtures_train", 10), ("fixtures", 10))
MARKERS = {"<|im_start|>": 248045, "<|im_end|>": 248046, "<think>": 248068, "</think>": 248069}
GGUF = "violett-adapter-3-Q4_K_M.gguf"
# Keep the flat-copy recipes independent of the Lab package.
THINK_CONTEXT = 65536
THINK_OUTPUT = 49152


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def load_training_sets(repo, sets):
    """Load explicit training directories. No CLI accepts a split override."""
    root = repo.resolve() / "benchmarks/phase_1_adapter"
    rows = []
    for name, count in sets:
        require(
            name
            in {
                "fixtures",
                "fixtures_train",
                "fixtures_train_v2",
                "fixtures_train_v3",
                "fixtures_train_v4",
                "fixtures_train_v5",
                "fixtures_train_v6",
                "fixtures_train_v7",
            },
            f"Invalid training directory: {name}",
        )
        folder = root / name
        require(folder.resolve() == folder, f"Unexpected training directory redirect: {name}")
        files = sorted(folder.glob("*.json"))
        require(len(files) == count, f"Expected {count} examples in {folder}")
        for path in files:
            require(path.resolve() == path, f"Unexpected fixture link: {path}")
            row = json.loads(path.read_text(encoding="utf-8"))
            require(
                row["id"] == path.stem
                and not row["id"].startswith("heldout-")
                and all(
                    isinstance(row[k], str) and row[k].strip() == row[k] != ""
                    for k in ("task", "expected")
                ),
                f"Invalid training fixture: {path}",
            )
            rows.append(row)
    for key in ("id", "task"):
        require(len({r[key] for r in rows}) == len(rows), f"Duplicate training {key}")
    return rows


def read_examples(repo):
    return load_training_sets(repo, TRAIN_SETS)


def chat_body(tag, task, *, think=False):
    """Match the single-user request in phase_1_adapter._answer and OllamaProvider._chat."""
    return {
        "model": tag,
        "messages": [{"role": "user", "content": task}],
        "tools": [],
        "stream": True,
        "truncate": False,
        "shift": False,
        "options": {
            "num_ctx": THINK_CONTEXT if think else 8192,
            "num_predict": THINK_OUTPUT if think else 2048,
            "temperature": 0,
            "seed": 42,
            "top_p": 1,
            "top_k": 1,
        },
        "think": think,
    }


def encode_example(tok, row, *, think=False):
    messages = chat_body(BASE_TAG, row["task"], think=think)["messages"]
    prompt = tok.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, enable_thinking=think
    )
    expected_prompt = f"<|im_start|>user\n{row['task']}<|im_end|>\n<|im_start|>assistant\n<think>\n"
    completion = row["expected"]
    if think:
        require(row["answer"] == completion and row["thinking"].strip(), "Invalid teacher trace")
        completion = f"{row['thinking']}\n</think>\n\n{row['answer']}"
    else:
        expected_prompt += "\n</think>\n\n"
    require(prompt == expected_prompt, f"Unexpected chat template for {row['id']}")
    prompt_ids = tok.encode(prompt, add_special_tokens=False)
    answer_ids = tok.encode(completion, add_special_tokens=False)
    markers = [index for index in answer_ids if index in MARKERS.values()]
    require(answer_ids and markers == ([MARKERS["</think>"]] if think else []), "Invalid answer")
    target = answer_ids + [tok.eos_token_id]
    ids = prompt_ids + target
    require(
        (
            len(prompt_ids) <= THINK_CONTEXT - THINK_OUTPUT and len(target) <= THINK_OUTPUT
            if think
            else len(ids) <= 1024
        )
        and ids == tok.encode(prompt + completion + "<|im_end|>", add_special_tokens=False),
        f"Truncation or token boundary mismatch: {row['id']}",
    )
    return prompt, {"input_ids": ids, "labels": [-100] * len(prompt_ids) + target}


def api(client, endpoint, **body):
    response = client.post(endpoint, json=body) if body else client.get(endpoint)
    response.raise_for_status()
    data = response.json()
    require(
        not data.get("error") and not data.get("remote_host") and not data.get("remote_model"),
        f"Expected a local Ollama response from {endpoint}",
    )
    return data


def release(client, tag):
    api(client, "/api/generate", model=tag, keep_alive=0, stream=False, think=False)
    for _ in range(60):
        if not api(client, "/api/ps")["models"]:
            return
        time.sleep(0.25)
    raise RuntimeError("Ollama did not release the GPU")


def verify_prompts(client, tag, tok, rows, *, think=False):
    """Check the installed GGUF vocabulary and actual Ollama rendering, without sampling."""
    require(not api(client, "/api/ps")["models"], "Start with Ollama idle and no models loaded")
    info = api(client, "/api/show", model=tag, verbose=True)
    require(info["details"]["quantization_level"] == "Q4_K_M", f"Wrong quantization: {tag}")
    meta = info["model_info"]
    vocab = meta.get("tokenizer.ggml.tokens")
    require(isinstance(vocab, list), "Ollama /api/show verbose must expose the GGUF vocabulary")
    require(
        not meta.get("tokenizer.ggml.add_bos_token")
        and not meta.get("tokenizer.ggml.add_eos_token"),
        "Unexpected automatic BOS/EOS",
    )
    for marker, index in MARKERS.items():
        require(
            tok.encode(marker, add_special_tokens=False) == [index] and vocab[index] == marker,
            f"Token mismatch for {marker}",
        )
    require(
        tok.eos_token_id == meta.get("tokenizer.ggml.eos_token_id") == MARKERS["<|im_end|>"],
        "Expected <|im_end|> as target EOS",
    )
    examples = []
    try:
        for row in rows:
            prompt, example = encode_example(tok, row, think=think)
            body = chat_body(tag, row["task"], think=think)
            response = api(client, "/api/chat", **body, _debug_render_only=True)
            rendered = response.get("_debug_info", {}).get("rendered_template")
            if not think and (not examples or rendered != prompt):
                print("Training prompt:", repr(prompt))
                print("Provider /api/chat:", json.dumps(body, ensure_ascii=False))
                print("Ollama rendered:", repr(rendered))
            require(
                response.get("model") == tag and rendered == prompt,
                f"{row['id']}: Ollama render-only unavailable or different from training",
            )
            for index in set(example["input_ids"]):
                require(
                    tok.convert_ids_to_tokens(index) == vocab[index],
                    f"{row['id']}: GGUF vocabulary mismatch at {index}",
                )
            examples.append(example)
    finally:
        release(client, tag)
    print(f"{tag}: {len(examples)} prompts matched. Token IDs: {MARKERS}")
    return examples, info


def attach_lora(model):
    from peft import LoraConfig, get_peft_model

    # Freeze in place. Upcasting all frozen tables to FP32 would spike VRAM on the 5080.
    model.requires_grad_(False)
    model.activation_checkpointing_enable(activation_checkpointing_kwargs={"use_reentrant": False})
    # Limit changes to the text backbone. Qwen3.5 interleaves full and linear attention.
    config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=(
            r"model\.language_model\.layers\.\d+\."
            r"(self_attn\.(q_proj|k_proj|v_proj|o_proj)|linear_attn\.(in_proj_qkv|out_proj)"
            r"|mlp\.(gate_proj|up_proj|down_proj))"
        ),
    )
    return get_peft_model(model, config)


def shuffled_batches(rows, epochs):
    """Reproduce the original v3 shuffle, including the previous epoch's order."""
    order = list(range(len(rows)))
    rng = random.Random(42)
    for _ in range(epochs):
        rng.shuffle(order)
        yield [order[i : i + 5] for i in range(0, len(order), 5)]


def _chunked_loss(model, batch):
    """Checkpoint the vocabulary projection to avoid retaining the entire logits tensor."""
    from torch.nn.functional import cross_entropy
    from torch.utils.checkpoint import checkpoint

    # LoRA modules are installed in the base model's layers.
    base = model.get_base_model()
    hidden = base.model(input_ids=batch["input_ids"], use_cache=False)[0][:, :-1]
    labels = batch["labels"][:, 1:]
    mask = labels != -100
    states, tokens = hidden[mask], labels[mask]

    def project(x, y):
        return cross_entropy(base.lm_head(x).float(), y, reduction="sum")

    return sum(
        checkpoint(project, x, y, use_reentrant=False)
        for x, y in zip(states.split(128), tokens.split(128), strict=True)
    ) / len(tokens)


def train(examples, batches, out, learning_rate):
    import torch
    from transformers import BitsAndBytesConfig, Qwen3_5ForConditionalGeneration, set_seed

    require(torch.cuda.is_available() and torch.cuda.is_bf16_supported(), "CUDA BF16 required")
    set_seed(42)
    model = Qwen3_5ForConditionalGeneration.from_pretrained(
        BASE,
        revision=REVISION,
        dtype=torch.bfloat16,
        device_map={"": 0},
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
            llm_int8_skip_modules=["lm_head", "model.visual"],
        ),
    )
    model.config.text_config.use_cache = False
    model = attach_lora(model)
    model.train()
    model.print_trainable_parameters()
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=learning_rate)
    for epoch, groups in enumerate(batches, start=1):
        total = 0.0
        for group in groups:
            optimizer.zero_grad(set_to_none=True)
            for index in group:
                example = examples[index]
                batch = {k: torch.tensor([v], device="cuda") for k, v in example.items()}
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    if len(example["input_ids"]) > 1024:
                        loss = _chunked_loss(model, batch)
                    else:
                        loss = model(**batch, use_cache=False).loss
                total += loss.detach().item()
                (loss / len(group)).backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
            optimizer.step()
        print(f"Epoch {epoch}/{len(batches)} loss {total / len(examples):.5f}")
    model.save_pretrained(out, safe_serialization=True)


def merge(out, tok):
    import torch
    from peft import PeftModel
    from transformers import Qwen3_5ForConditionalGeneration

    # Never merge LoRA weights into the 4-bit training copy.
    base = Qwen3_5ForConditionalGeneration.from_pretrained(
        BASE, revision=REVISION, dtype=torch.bfloat16, device_map={"": "cpu"}
    )
    model = PeftModel.from_pretrained(base, out).merge_and_unload(safe_merge=True)
    model.save_pretrained(out / "merged-hf", safe_serialization=True, max_shard_size="4GB")
    tok.save_pretrained(out / "merged-hf")


def modelfile(source, gguf=GGUF):
    """Keep Ollama's own template, parser, renderer, projector and parameter lines intact."""
    require(
        re.search(r"(?m)^TEMPLATE ", source) and re.search(r"(?m)^PARAMETER ", source),
        "The base Modelfile must contain TEMPLATE and PARAMETER",
    )
    text, count = re.subn(r"(?m)^FROM [^\r\n]+", f"FROM ./{gguf}", source, count=1)
    require(count == 1, "Missing model FROM directive")
    return text


def verify_import(base, candidate):
    require(candidate["template"] == base["template"], "Ollama template changed")
    for key in ("renderer", "parser", "system", "messages"):
        require(candidate.get(key) == base.get(key), f"Ollama {key} changed")

    def params(info):
        return sorted(
            line for line in info["modelfile"].splitlines() if line.startswith("PARAMETER ")
        )

    require(params(base) == params(candidate), "Ollama parameters changed")


def installed_digest(client, target):
    """Read the unabridged Ollama manifest digest of the exact imported tag."""
    matches = [m.get("digest") for m in api(client, "/api/tags")["models"] if m["name"] == target]
    require(
        len(matches) == 1
        and isinstance(matches[0], str)
        and re.fullmatch("[0-9a-f]{64}", matches[0]),
        f"Missing, ambiguous or invalid Ollama digest for {target}",
    )
    return matches[0]


def argument_parser(description, *, epochs=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Fixture repository root (defaults to this checkout)",
    )
    parser.add_argument("--out", type=Path, help="Default: runtime/adapter-out-vN in the repo")
    parser.add_argument(
        "--epochs",
        type=int,
        choices=(epochs - 1, epochs, epochs + 1) if epochs else None,
        help="Override the recipe's epoch count",
    )
    parser.add_argument("--llama-cpp", type=Path, help="llama.cpp source checkout")
    parser.add_argument("--quantizer", type=Path, help="Path to llama-quantize.exe")
    parser.add_argument("--llama-python", type=Path, default=Path(sys.executable))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-only",
        action="store_true",
        help="Check fixtures and baseline prompt parity, then exit",
    )
    mode.add_argument("--export-only", action="store_true", help="Reuse this run's saved LoRA")
    return parser


def run(
    *,
    description,
    load_rows,
    schedule,
    learning_rate,
    epochs,
    target,
    gguf,
    output_dir,
    args=None,
    expected_prompts=None,
    teacher_digest=None,
    think=False,
):
    """Share the Ollama checks, masked loss, merge and export across recipes."""
    if args is None:
        args = argument_parser(description, epochs=epochs).parse_args()
    if args.epochs is not None:
        epochs = args.epochs
    require(epochs > 0, "Epochs must be positive")
    out = (args.out or args.repo / "runtime" / output_dir).resolve()
    rows = load_rows(args.repo)
    if expected_prompts is not None:
        require(
            len(rows) == expected_prompts, f"Expected {expected_prompts} examples, got {len(rows)}"
        )
    batches = list(schedule(rows, epochs))
    fingerprint = sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    print(f"Training fixtures SHA-256: {fingerprint}")
    print(
        f"{len(rows)} examples, {epochs} epochs, {sum(map(len, batches))} updates, LR {learning_rate}"
    )
    import httpx
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(BASE, revision=REVISION)
    with httpx.Client(base_url=HOST, trust_env=False, timeout=180) as client:
        verify = verify_prompts
        if teacher_digest is not None:
            require(installed_digest(client, BASE_TAG) == teacher_digest, "Teacher digest changed")
        if think or teacher_digest is not None:
            verify = partial(verify_prompts, think=True)
        examples, base = verify(client, BASE_TAG, tok, rows)
        if expected_prompts is not None:
            require(
                len(examples) == expected_prompts,
                f"{BASE_TAG}: expected {expected_prompts} matched prompts, got {len(examples)}",
            )
        if args.check_only:
            return
        source = modelfile(base["modelfile"], gguf)
        require(args.llama_cpp and args.quantizer, "Supply --llama-cpp and --quantizer")
        converter = args.llama_cpp.resolve() / "convert_hf_to_gguf.py"
        require(converter.is_file() and args.quantizer.is_file(), "Missing llama.cpp tools")
        require(shutil.which("ollama"), "Ollama CLI required on PATH")
        require(
            target not in {m["name"] for m in api(client, "/api/tags")["models"]},
            f"{target} already exists, refusing to overwrite it",
        )
        if not args.export_only:
            if teacher_digest is None:
                out.mkdir(parents=True, exist_ok=False)
            else:
                require(
                    list(out.iterdir()) == [out / "thinking-traces.json"],
                    "Expected only the teacher trace cache in the output directory",
                )
            train(examples, batches, out, learning_rate)
            import torch

            gc.collect()
            torch.cuda.empty_cache()
        merge(out, tok)
        gc.collect()
        fp16 = out / "merged-f16.gguf"
        subprocess.run(
            [
                args.llama_python,
                converter,
                out / "merged-hf",
                "--outtype",
                "f16",
                "--no-mtp",
                "--outfile",
                fp16,
            ],
            check=True,
        )
        subprocess.run([args.quantizer.resolve(), fp16, out / gguf, "Q4_K_M"], check=True)
        (out / "Modelfile").write_text(source, encoding="utf-8", newline="\n")
        subprocess.run(
            ["ollama", "create", target, "-f", "Modelfile"],
            cwd=out,
            check=True,
            env={**os.environ, "OLLAMA_HOST": HOST},
        )
        matched, imported = verify(client, target, tok, rows)
        if expected_prompts is not None:
            require(
                len(matched) == expected_prompts,
                f"{target}: expected {expected_prompts} matched prompts, got {len(matched)}",
            )
        verify_import(base, imported)
        digest = installed_digest(client, target)
        print(f"Verified {target} from {out / gguf}")
        print(f"Ollama digest for {target}: {digest}")


def main(args=None):
    run(
        args=args,
        description=__doc__,
        load_rows=read_examples,
        schedule=shuffled_batches,
        learning_rate=1e-4,
        epochs=4,
        target=TARGET,
        gguf=GGUF,
        output_dir="adapter-out-v3",
    )


if __name__ == "__main__":
    main()
