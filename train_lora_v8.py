"""Train adapter 6 on 190 examples, with all five families in each update."""

import train_lora_v3 as pipeline
import train_lora_v5 as v5
from train_lora_v4 import balanced_batches, load_balanced

# Keep v6's flat imports, but never inherit v5's retention examples.
# ruff: noqa: F401
TRAIN_SETS = (
    ("fixtures_train_v5", 60),
    ("fixtures_train_v4", 40),
    ("fixtures_train_v3", 40),
    ("fixtures_train_v2", 30),
    ("fixtures_train", 10),
)
LEARNING_RATE = 5e-5
EPOCHS = 2
TARGET = "violett-adapter-8:latest"
GGUF = "violett-adapter-8-Q4_K_M.gguf"


def read_examples(repo):
    return load_balanced(repo, TRAIN_SETS, 36)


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
        output_dir="adapter-out-v8",
        expected_prompts=180,
    )


if __name__ == "__main__":
    main()
