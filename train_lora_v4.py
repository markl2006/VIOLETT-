"""Train adapter 4 with one example per family in every optimizer update.

Run from the repo with train_lora_v3.py alongside this file. All versions
use the same pinned base, Ollama prompt checks, answer masking and GGUF export.
"""

import random
from collections import Counter

import train_lora_v3 as pipeline

FAMILIES = ("memory", "planning", "reasoning", "robustness", "tools")
TRAIN_SETS = (
    ("fixtures_train_v3", 40),
    ("fixtures_train_v2", 30),
    ("fixtures_train", 10),
    ("fixtures", 10),
)
LEARNING_RATE = 5e-5
EPOCHS = 2
TARGET = "violett-adapter-4:latest"
GGUF = "violett-adapter-4-Q4_K_M.gguf"


def load_balanced(repo, sets, per_family):
    rows = pipeline.load_training_sets(repo, sets)
    counts = Counter(row["family"] for row in rows)
    pipeline.require(
        counts == dict.fromkeys(FAMILIES, per_family), f"Unbalanced training set: {counts}"
    )
    return rows


def read_examples(repo):
    return load_balanced(repo, TRAIN_SETS, 18)


def balanced_batches(rows, epochs, *, families=FAMILIES):
    """Shuffle within each family, then pair without replacement for equal mean losses."""
    by_family = {family: [] for family in families}
    for index, row in enumerate(rows):
        by_family[row["family"]].append(index)
    rng = random.Random(42)
    for _ in range(epochs):
        for indices in by_family.values():
            rng.shuffle(indices)
        yield list(zip(*by_family.values(), strict=True))


def main(args=None):
    pipeline.run(
        args=args,
        description=__doc__,
        load_rows=read_examples,
        schedule=balanced_batches,
        learning_rate=LEARNING_RATE,
        epochs=EPOCHS,
        target=TARGET,
        gguf=GGUF,
        output_dir="adapter-out-v4",
    )


if __name__ == "__main__":
    main()
