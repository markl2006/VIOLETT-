"""Train one Phase 1 family from procedural fixtures and their gold solutions.

Use python -m benchmarks.phase_1_adapter.train_lora_v11 --family planning ...
or copy this file alongside train_lora_v3.py and train_lora_v4.py on the PC.
The base model is used for render-only parity checks, never for distillation.
"""

import json
from functools import partial

import train_lora_v3 as pipeline
from train_lora_v4 import FAMILIES, load_balanced
from train_lora_v4 import balanced_batches as family_batches

PER_FAMILY = 150
TRAIN_SETS = (("fixtures_train_v7", PER_FAMILY * len(FAMILIES)),)
LEARNING_RATE = 5e-5
EPOCHS = 3


def read_examples(repo, family):
    """Join gold solutions by ID. A stale or redirected sidecar invalidates the run."""
    pipeline.require(family in FAMILIES, "Unknown family")
    rows = load_balanced(repo, TRAIN_SETS, PER_FAMILY)
    path = repo.resolve() / "benchmarks/phase_1_adapter/fixtures_train_v7.thinking.json"
    pipeline.require(path.resolve() == path and path.is_file(), "Expected the v7 gold sidecar")
    gold = json.loads(path.read_text(encoding="utf-8"))
    pipeline.require(
        isinstance(gold, dict) and gold.keys() == {row["id"] for row in rows},
        "Gold sidecar IDs must match the v7 fixtures",
    )
    examples = []
    for row in rows:
        key = row["id"]
        thinking = gold[key]
        pipeline.require(
            key.startswith(f"train-v7-{row['family']}-")
            and isinstance(thinking, str)
            and thinking.endswith(row["expected"]),
            f"Missing or mismatched gold solution for {key}",
        )
        if row["family"] == family:
            examples.append({**row, "thinking": thinking, "answer": row["expected"]})
    return examples


def balanced_batches(rows, epochs):
    """Shuffle this family's examples without replacement in each epoch."""
    pipeline.require(len({row["family"] for row in rows}) == 1, "Expected a single family")
    return family_batches(rows, epochs, families=(rows[0]["family"],))


def main(args=None):
    if args is None:
        parser = pipeline.argument_parser(__doc__, epochs=EPOCHS)
        parser.add_argument("--family", choices=FAMILIES, required=True)
        args = parser.parse_args()
        if not args.check_only and not (args.llama_cpp and args.quantizer):
            parser.error("--llama-cpp and --quantizer are required for export")

    family = args.family
    pipeline.run(
        args=args,
        description=__doc__,
        load_rows=partial(read_examples, family=family),
        schedule=balanced_batches,
        learning_rate=LEARNING_RATE,
        epochs=EPOCHS,
        target=f"violett-adapter-v11-{family}:latest",
        gguf=f"violett-adapter-v11-{family}-Q4_K_M.gguf",
        output_dir=f"adapter-out-v11-{family}",
        expected_prompts=PER_FAMILY,
        think=True,
    )


if __name__ == "__main__":
    main()
