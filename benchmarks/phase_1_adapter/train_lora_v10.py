"""Distill a single Phase 1 family from the local Qwen teacher and export its LoRA.

Use python -m benchmarks.phase_1_adapter.train_lora_v10 --family planning ...
or copy this script alongside train_lora_v3.py and train_lora_v4.py on the PC.
The first --check-only run also builds the private trace cache.
"""

import json
import os
from functools import partial
from hashlib import sha256
from tempfile import NamedTemporaryFile

import train_lora_v3 as pipeline
from train_lora_v4 import FAMILIES, load_balanced
from train_lora_v4 import balanced_batches as family_batches

TRAIN_SETS = (
    ("fixtures_train_v5", 60),
    ("fixtures_train_v4", 40),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v2", 30),
    ("fixtures_train", 10),
)
PER_FAMILY = 36
LEARNING_RATE = 5e-5
EPOCHS = 2
CACHE_NAME = "thinking-traces.json"
chat_body = partial(pipeline.chat_body, think=True)


def read_examples(repo, family):
    pipeline.require(family in FAMILIES, "Unknown family")
    rows = load_balanced(repo, TRAIN_SETS, PER_FAMILY)
    return [row for row in rows if row["family"] == family]


def balanced_batches(rows, epochs):
    """One family is active, so a balanced update consumes one retained example."""
    pipeline.require(len({r["family"] for r in rows}) == 1, "Expected a single family")
    return family_batches(rows, epochs, families=(rows[0]["family"],))


def trace_for(row, reply):
    """Discard wrong, incomplete and empty teacher responses. Never normalize the answer."""
    pipeline.require(reply.get("model") == pipeline.BASE_TAG, "Teacher tag changed")
    message = reply["message"]
    thinking = message.get("thinking")
    answer = message.get("content")
    if (
        reply.get("done") is not True
        or reply.get("done_reason") != "stop"
        or not isinstance(thinking, str)
        or not thinking.strip()
        or answer != row["expected"]
    ):
        return None
    return {**row, "thinking": thinking, "answer": answer}


def _check_teacher(client, digest):
    pipeline.require(
        pipeline.installed_digest(client, pipeline.BASE_TAG) == digest,
        "Teacher digest changed",
    )
    models = pipeline.api(client, "/api/ps")["models"]
    pipeline.require(
        len(models) == 1
        and models[0]["name"] == pipeline.BASE_TAG
        and models[0]["digest"] == digest
        and models[0]["context_length"] == pipeline.THINK_CONTEXT,
        "Unexpected teacher residency",
    )


def _collect(client, rows, digest):
    kept = []
    try:
        for row in rows:
            body = chat_body(pipeline.BASE_TAG, row["task"])
            # A single JSON reply keeps message.content separate from message.thinking.
            body["stream"] = False
            reply = pipeline.api(client, "/api/chat", **body)
            _check_teacher(client, digest)
            trace = trace_for(row, reply)
            if trace is not None:
                kept.append(trace)
    finally:
        pipeline.release(client, pipeline.BASE_TAG)
    return kept


def _load_cache(path, signature, rows):
    pipeline.require(path.resolve() == path, "Unexpected trace cache redirect")
    data = json.loads(path.read_text(encoding="utf-8"))
    pipeline.require(data["source"] == signature, "Teacher, options or training fixtures changed")
    kept = data["traces"]
    originals = {r["id"]: r for r in rows}
    seen = set()
    for trace in kept:
        key = trace["id"]
        pipeline.require(
            key in originals
            and key not in seen
            and isinstance(trace["thinking"], str)
            and trace["thinking"].strip()
            and trace
            == {
                **originals[key],
                "thinking": trace["thinking"],
                "answer": originals[key]["expected"],
            },
            "Invalid cached training trace",
        )
        seen.add(key)
    pipeline.require(
        data["kept"] == len(kept) and data["skipped"] == len(rows) - len(kept),
        "Trace cache counts changed",
    )
    return kept


def distill(client, rows, out, *, export_only=False):
    """Bind the local cache to the teacher manifest, request and exact ordered fixtures."""
    pipeline.require(len(rows) == PER_FAMILY, "Expected 36 training tasks")
    pipeline.require(not pipeline.api(client, "/api/ps")["models"], "Start with Ollama idle")
    digest = pipeline.installed_digest(client, pipeline.BASE_TAG)
    signature = {
        "teacher_digest": digest,
        "family": rows[0]["family"],
        "request": {**chat_body(pipeline.BASE_TAG, ""), "stream": False},
        "fixtures_sha256": sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
    }
    path = out / CACHE_NAME
    if path.exists():
        kept = _load_cache(path, signature, rows)
    else:
        pipeline.require(not export_only, "Export requires the original thinking trace cache")
        pipeline.require(
            not out.exists() or not any(out.iterdir()), "Output directory is not empty"
        )
        info = pipeline.api(client, "/api/show", model=pipeline.BASE_TAG)
        meta = info["model_info"]
        architecture = meta["general.architecture"]
        pipeline.require(
            info["details"]["quantization_level"] == "Q4_K_M"
            and "thinking" in info["capabilities"]
            and meta[f"{architecture}.context_length"] >= pipeline.THINK_CONTEXT,
            f"Teacher must support Q4_K_M, thinking and a {pipeline.THINK_CONTEXT}-token context",
        )
        out.mkdir(parents=True, exist_ok=True)
        kept = _collect(client, rows, digest)
        data = {
            "source": signature,
            "kept": len(kept),
            "skipped": len(rows) - len(kept),
            "traces": kept,
        }
        # Restrict file permissions, and publish only complete JSON after the final stop.
        with NamedTemporaryFile("w", encoding="utf-8", dir=out, suffix=".tmp", delete=False) as tmp:
            json.dump(data, tmp, ensure_ascii=False)
        os.replace(tmp.name, path)
    print(f"kept {len(kept)}/{len(rows)} thinking traces, skipped {len(rows) - len(kept)}")
    pipeline.require(kept, "No correct thinking traces available for training")
    return kept, digest


def main(args=None):
    if args is None:
        parser = pipeline.argument_parser(__doc__, epochs=EPOCHS)
        parser.add_argument("--family", choices=FAMILIES, required=True)
        args = parser.parse_args()
        if not args.check_only and not (args.llama_cpp and args.quantizer):
            parser.error("--llama-cpp and --quantizer are required for export")

    import httpx

    family = args.family
    rows = read_examples(args.repo, family)
    output_dir = f"adapter-out-v10-{family}"
    out = (args.out or args.repo / "runtime" / output_dir).resolve()
    with httpx.Client(base_url=pipeline.HOST, trust_env=False, timeout=3600) as client:
        kept, digest = distill(client, rows, out, export_only=args.export_only)
    pipeline.run(
        args=args,
        description=__doc__,
        load_rows=lambda repo: kept,
        schedule=balanced_batches,
        learning_rate=LEARNING_RATE,
        epochs=EPOCHS,
        target=f"violett-adapter-v10-{family}:latest",
        gguf=f"violett-adapter-v10-{family}-Q4_K_M.gguf",
        output_dir=output_dir,
        expected_prompts=len(kept),
        teacher_digest=digest,
    )


if __name__ == "__main__":
    main()
